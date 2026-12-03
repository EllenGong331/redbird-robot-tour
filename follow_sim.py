#!/usr/bin/env python3
"""Astribot planar chassis demo driven by the camera status file."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import mujoco
import numpy as np

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / 'robot/astribot_descriptions/mjcf/astribot_s1_mjcf/astribot_s1_with_gripper.xml'


def guide_permission(path):
    if path is None:
        return True, None
    from guide_core import fresh_json
    command = fresh_json(path)
    return bool(command and command.get('phase') == 'cruising' and not command.get('busy')), command


class GestureController:
    def __init__(self, drive):
        self.drive = drive
        m, d = drive.model, drive.data
        self.names = ['astribot_head_joint_2', 'astribot_arm_right_joint_1',
                      'astribot_arm_right_joint_2', 'astribot_arm_right_joint_4']
        self.ids = [m.actuator(n).id for n in self.names]
        self.rest = d.ctrl[self.ids].copy()
        self.current = self.rest.copy()

    def step(self, command, stationary):
        m, d = self.drive.model, self.drive.data
        target = self.rest.copy()
        if command and stationary and command.get('phase') == 'guiding':
            elapsed = time.time() - float(command.get('gesture_started', 0))
            duration = max(0.1, min(30, float(command.get('gesture_duration', 0))))
            if 0 <= elapsed < duration:
                envelope = min(1, elapsed / 0.5, (duration - elapsed) / 0.5)
                name = command.get('gesture')
                if name == 'nod':
                    target[0] += 0.18 * math.sin(elapsed * 5) * envelope
                elif name == 'wave':
                    target[1:] += np.array([-0.4, -0.55, 0.5 + 0.18 * math.sin(elapsed * 7)]) * envelope
                elif name == 'point_right':
                    target[1:] += np.array([-0.45, -0.65, 0.15]) * envelope
        # Rate limits and joint limits also apply to model-proposed gestures.
        delta = np.clip(target - self.current, -0.7 * m.opt.timestep, 0.7 * m.opt.timestep)
        self.current += delta
        for k, i in enumerate(self.ids):
            j = m.actuator_trnid[i, 0]
            if m.jnt_limited[j]:
                self.current[k] = np.clip(self.current[k], *m.jnt_range[j])
        d.ctrl[self.ids] = self.current
        return bool(np.max(np.abs(self.current - self.rest)) < 0.01)


def read_motion_signal(path, timeout=0.5, now=None):
    """Fail closed on a stopped camera, stale frames, or a missing/bad status."""
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
        age = (time.time() if now is None else now) - float(payload['updated_at_unix'])
        frame_age = float(payload['frame_age_seconds'])
        valid = (math.isfinite(age) and 0 <= age <= timeout
                 and math.isfinite(frame_age) and 0 <= frame_age <= timeout)
        moving = (valid and payload.get('state') == 'moving'
                  and payload.get('can_move') is True and not payload.get('error'))
        return bool(moving)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


class AstribotDrive:
    """Use the supplied model's x/y/yaw position actuators, without editing qpos."""
    def __init__(self, model_path=MODEL, speed=0.25):
        self.model = m = mujoco.MjModel.from_xml_path(str(Path(model_path).resolve()))
        self.data = d = mujoco.MjData(m)
        self.speed = speed
        self.joints = [m.joint('astribot_chassis_' + n).id for n in ('x', 'y', 'zrot')]
        self.qadr = m.jnt_qposadr[self.joints]
        self.dadr = m.jnt_dofadr[self.joints]
        self.actuators = [m.actuator('astribot_chassis_' + n).id for n in ('x', 'y', 'zrot')]
        self.base = m.body('chassis_base').id
        # Hold the upper body in its initial posture with gravity compensation.
        m.body_gravcomp[1:] = 1
        for i in range(m.nu):
            if m.actuator_trntype[i] == mujoco.mjtTrn.mjTRN_JOINT:
                joint_id = m.actuator_trnid[i, 0]
                d.ctrl[i] = d.qpos[m.jnt_qposadr[joint_id]]
        # The supplied chassis position servos lack derivative feedback.
        # Add damping so a zero-speed hold brakes rather than oscillates.
        mass = float(m.body_mass.sum())
        for i in self.actuators:
            kp = m.actuator_gainprm[i, 0]
            m.actuator_biasprm[i, 2] = -2 * math.sqrt(kp * mass)
        self.target = d.qpos[self.qadr].copy()
        self.moving = False
        mujoco.mj_forward(m, d)

    def step(self, moving):
        m, d = self.model, self.data
        if not moving and self.moving:
            # Brake at the current location, not at a target ahead of the robot.
            self.target[:] = d.qpos[self.qadr]
        if moving:
            # x/y slide axes are expressed in the chassis' original frame.
            yaw = d.qpos[self.qadr[2]]
            self.target[0] += self.speed * math.cos(yaw) * m.opt.timestep
            self.target[1] += self.speed * math.sin(yaw) * m.opt.timestep
        d.ctrl[self.actuators] = self.target
        self.moving = moving
        # Physics continues during WAITING, including braking and posture hold.
        mujoco.mj_step(m, d)

    @property
    def position(self):
        return self.data.xpos[self.base].copy()


def main():
    p = argparse.ArgumentParser(description='摄像头 MOVING/WAITING 控制 Astribot MuJoCo 底盘')
    p.add_argument('--model', type=Path, default=MODEL)
    p.add_argument('--status-file', type=Path, default=ROOT / 'follower_status.json')
    p.add_argument('--speed', type=float, default=0.25, help='前进速度，米/秒')
    p.add_argument('--timeout', type=float, default=0.5, help='摄像头状态超时时间，秒')
    p.add_argument('--external-camera', action='store_true', help='只启动仿真，读取已经运行的 follower.py')
    p.add_argument('--camera', type=int, default=0)
    p.add_argument('--near-ratio', type=float, default=0.10)
    p.add_argument('--far-ratio', type=float, default=0.08)
    p.add_argument('--guide-control', type=Path, help='讲解控制文件；启用后丢失心跳即停车')
    p.add_argument('--robot-status', type=Path, default=ROOT / 'runtime/robot_status.json')
    args = p.parse_args()
    if not math.isfinite(args.speed) or not 0 < args.speed <= 1:
        p.error('speed 必须大于 0 且不超过 1 米/秒')
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        p.error('timeout 必须大于 0')
    if not 0 < args.far_ratio < args.near_ratio <= 1:
        p.error('比例需要满足 0 < far-ratio < near-ratio <= 1')
    drive = AstribotDrive(args.model, args.speed)
    gestures = GestureController(drive)
    stopped_since = time.monotonic()
    camera = None
    try:
        if not args.external_camera:
            from follower import write_status
            write_status(args.status_file, 'starting', [], None)
            camera = subprocess.Popen([
                sys.executable, str(ROOT / 'follower.py'), '--camera', str(args.camera),
                '--status-file', str(args.status_file), '--near-ratio', str(args.near_ratio),
                '--far-ratio', str(args.far_ratio),
            ], cwd=ROOT)
        import mujoco.viewer
        print('仿真已启动：绿灯=MOVING，红灯=WAITING。关闭 MuJoCo 窗口或摄像头窗口即可结束。', flush=True)
        previous = None
        with mujoco.viewer.launch_passive(drive.model, drive.data) as viewer:
            viewer.cam.distance = 3.5
            viewer.cam.azimuth = 135
            viewer.cam.elevation = -20
            while viewer.is_running():
                started = time.monotonic()
                if camera is not None and camera.poll() is not None:
                    print('摄像头程序已结束，停止仿真。', flush=True)
                    break
                permission, command = guide_permission(args.guide_control)
                moving = read_motion_signal(args.status_file, args.timeout) and permission
                if moving != previous:
                    print('MOVING：向前行走' if moving else 'WAITING：停车等待（无人/信号异常/过期）', flush=True)
                    previous = moving
                with viewer.lock():
                    stationary = np.linalg.norm(drive.data.qvel[drive.dadr]) < 0.005 and not moving
                    if not stationary:
                        stopped_since = time.monotonic()
                    ready = stationary and time.monotonic() - stopped_since >= 0.3
                    gesture_done = gestures.step(command, ready)
                    drive.step(moving)
                    viewer.cam.lookat[:] = drive.position + [0, 0, 0.65]
                    viewer.user_scn.ngeom = 1
                    mujoco.mjv_initGeom(
                        viewer.user_scn.geoms[0], mujoco.mjtGeom.mjGEOM_SPHERE,
                        np.array([0.07, 0.07, 0.07]), drive.position + [0, 0, 1.85],
                        np.eye(3).ravel(), np.array([0.1, 0.9, 0.2, 1] if moving else [0.95, 0.15, 0.1, 1]),
                    )
                if args.guide_control:
                    from guide_core import atomic_json
                    atomic_json(args.robot_status, {
                        'updated_at_unix': time.time(), 'stopped': bool(ready),
                        'gesture_done': gesture_done, 'position': drive.position.tolist(),
                        'moving': bool(moving), 'phase': command.get('phase') if command else 'signal_lost',
                    })
                viewer.sync()
                remaining = drive.model.opt.timestep - (time.monotonic() - started)
                if remaining > 0:
                    time.sleep(remaining)
    except KeyboardInterrupt:
        pass
    finally:
        if camera is not None:
            camera.terminate() if camera.poll() is None else None
            try:
                camera.wait(timeout=3)
            except subprocess.TimeoutExpired:
                camera.kill()
                camera.wait()
            from follower import write_status
            write_status(args.status_file, 'stopped', [], None)


if __name__ == '__main__':
    main()
