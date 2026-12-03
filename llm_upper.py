"""Validate and execute model-generated upper-body trajectories in MuJoCo."""
import math
import threading
import time

import mujoco
import numpy as np

JOINTS = {f'{side}{i}':f'astribot_arm_{name}_joint_{i}'
          for side,name in [('r','right'),('l','left')] for i in range(1,8)}
JOINTS.update(hy='astribot_head_joint_1', hp='astribot_head_joint_2')
LIMITS = {f'{s}{i}':bounds for s in 'rl' for i,bounds in {
    1:(-.85,1.1),2:(-1.1,.35),3:(-.75,.75),4:(0,1.8),
    5:(-.7,.7),6:(-.45,.45),7:(-.55,.55)}.items()}
LIMITS.update(hy=(-.45,.45),hp=(-.25,.25))


def number(value,low,high):
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or not low<=value<=high:
        raise ValueError('动作参数超出允许范围或不是有限数值')
    return float(value)


def validate_motion(motion):
    if not isinstance(motion,dict):raise ValueError('每段必须包含 motion 动作对象')
    kind=motion.get('type')
    if kind=='rest':return {'type':'rest'}
    frames=motion.get('keyframes')
    if kind not in ('joint_keyframes','right_hand_path') or not isinstance(frames,list) or not 2<=len(frames)<=16:
        raise ValueError('动作需要 2–16 个上肢关键帧或右手轨迹点')
    checked=[];previous=-1
    for frame in frames:
        if not isinstance(frame,dict):raise ValueError('动作帧格式错误')
        at=number(frame.get('at'),0,1)
        if at<=previous:raise ValueError('动作帧时间必须严格递增')
        previous=at
        if kind=='joint_keyframes':
            joints=frame.get('joints')
            if not isinstance(joints,dict) or not joints:raise ValueError('动作帧需要 joints')
            if set(joints)-set(JOINTS):raise ValueError('模型动作只能控制白名单中的上肢关节')
            checked.append({'at':at,'joints':{k:number(v,*LIMITS[k]) for k,v in joints.items()}})
        else:
            xyz=frame.get('xyz')
            if not isinstance(xyz,list) or len(xyz)!=3:raise ValueError('右手轨迹需要 xyz 三维偏移')
            checked.append({'at':at,'xyz':[number(x,-.065,.065) for x in xyz]})
    if checked[0]['at']!=0 or checked[-1]['at']!=1:raise ValueError('动作帧需要以 at=0 开始、at=1 结束')
    return {'type':kind,'keyframes':checked}


class GeneratedUpperBody:
    def __init__(self,drive):
        self.drive=drive;m,d=drive.model,drive.data
        self.aliases=list(JOINTS)
        self.actuators=np.array([m.actuator(JOINTS[a]).id for a in self.aliases])
        self.jids=np.array([m.joint(JOINTS[a]).id for a in self.aliases])
        self.qadr=m.jnt_qposadr[self.jids];self.dadr=m.jnt_dofadr[self.jids]
        self.rest=d.ctrl[self.actuators].copy();self.current=self.rest.copy()
        self.motion={'type':'rest'};self.started=0;self.duration=1;self.done=True
        self.lock=threading.Lock()
        # Private kinematic state: the speech worker never edits live physics.
        self.ik_data=mujoco.MjData(m)
        self.right_indices=[self.aliases.index(f'r{i}') for i in range(1,8)]
        self.right_qadr=self.qadr[self.right_indices];self.right_dadr=self.dadr[self.right_indices]
        self.site=m.site('arm_right_tool').id
        self.ik_errors=[]

    def compile(self,motion):
        motion=validate_motion(motion)
        if motion['type']=='rest':return motion
        if motion['type']=='joint_keyframes':
            vectors=[]
            for frame in motion['keyframes']:
                target=self.rest.copy()
                for alias,value in frame['joints'].items():target[self.aliases.index(alias)]=value
                for k,j in enumerate(self.jids):
                    if self.drive.model.jnt_limited[j]:target[k]=np.clip(target[k],*self.drive.model.jnt_range[j])
                vectors.append(target.tolist())
        else:
            vectors=[];m=self.drive.model;d=self.ik_data
            d.qpos[:]=0
            # Damped least-squares IK starts from a comfortable raised hand.
            seed=[.5,-.45,0,1.3,0,0,0]
            d.qpos[self.right_qadr]=seed
            mujoco.mj_forward(m,d)
            base=self.drive.base
            R=d.xmat[base].reshape(3,3).copy();origin=d.xpos[base].copy()
            center=np.array([.28,-.23,.82])
            for frame in motion['keyframes']:
                target=origin+R@(center+np.array(frame['xyz']))
                error_norm=1
                for _ in range(100):
                    mujoco.mj_forward(m,d)
                    error=target-d.site_xpos[self.site]
                    error_norm=float(np.linalg.norm(error))
                    if error_norm<.006:break
                    jac=np.zeros((3,m.nv));mujoco.mj_jacSite(m,d,jac,None,self.site)
                    J=jac[:,self.right_dadr]
                    dq=J.T@np.linalg.solve(J@J.T+.003*np.eye(3),error)
                    d.qpos[self.right_qadr]+=np.clip(dq,-.12,.12)
                    for k,alias in enumerate([f'r{i}' for i in range(1,8)]):
                        j=self.jids[self.right_indices[k]]
                        lo,hi=LIMITS[alias]
                        if m.jnt_limited[j]:lo=max(lo,m.jnt_range[j,0]);hi=min(hi,m.jnt_range[j,1])
                        d.qpos[self.right_qadr[k]]=np.clip(d.qpos[self.right_qadr[k]],lo,hi)
                self.ik_errors.append(error_norm)
                if error_norm>.035:raise ValueError('模型生成的右手轨迹当前无法达到，保持停车并重新生成动作')
                vector=self.rest.copy();vector[self.right_indices]=d.qpos[self.right_qadr]
                vectors.append(vector.tolist())
        return {'type':'compiled','times':[f['at'] for f in motion['keyframes']],'vectors':vectors}

    def play(self,compiled,duration):
        with self.lock:
            self.motion=compiled;self.started=time.monotonic();self.duration=max(2.5,float(duration));self.done=False

    def relax(self):
        with self.lock:self.motion={'type':'rest'}

    def step(self,stationary,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            motion=self.motion;elapsed=now-self.started;duration=self.duration
        target=self.rest.copy()
        if stationary and motion.get('type')=='compiled' and 0<=elapsed<duration:
            f=elapsed/duration;frames=np.array(motion['vectors']);times=np.array(motion['times'])
            target=np.array([np.interp(f,times,frames[:,k]) for k in range(len(self.aliases))])
            ramp=min(1,elapsed/.9,(duration-elapsed)/.9)
            target=self.rest+max(0,ramp)*(target-self.rest)
        dt=self.drive.model.opt.timestep
        self.current+=np.clip(target-self.current,-.65*dt,.65*dt)
        self.drive.data.ctrl[self.actuators]=self.current
        actual=self.drive.data.qpos[self.qadr]
        velocities=self.drive.data.qvel[self.dadr]
        self.done=bool(np.max(np.abs(self.current-self.rest))<.008 and
                       # The supplied model settles about 0.084 rad away from
                       # the zero shoulder command due to its passive contacts.
                       np.max(np.abs(actual-self.rest))<.12 and np.max(np.abs(velocities))<.08)
        return self.done
