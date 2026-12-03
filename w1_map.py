"""USTValley west F6: metric conversion, public-corridor planning, MuJoCo export."""
from collections import deque
import heapq
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import cv2
import mapbox_earcut
import numpy as np

from follow_sim import ROOT, MODEL

SOURCE = ROOT / 'maps/USTValley'
OUTPUT = ROOT / 'outputs/w1_6f'


def load_scene():
    world = json.loads((SOURCE / 'public/maps/world.json').read_text())
    return next(s for s in world['scenes'] if s['id'] == 'interior_west_f6')


def surface_mask(surface, shape):
    mask = np.zeros(shape, np.uint8)
    for polygon in surface['polygons']:
        single = np.zeros(shape, np.uint8)
        for i, ring in enumerate(polygon):
            points = np.array([[p['x'], p['y']] for p in ring], np.int32)
            if len(points) >= 3:
                cv2.fillPoly(single, [points], 1 if i == 0 else 0)
        mask |= single
    if surface.get('line'):
        points = np.array([[p['x'], p['y']] for p in surface['line']], np.int32)
        cv2.polylines(mask, [points], False, 1, max(1, int(surface.get('strokeWidth', 4))))
    return mask


class FloorNavigation:
    def __init__(self, scene=None, radius=0.46, authorized_area=None, open_room_ids=None):
        self.scene = scene or load_scene()
        s = self.scene
        self.ppm = s['units']['pixelsPerMeter']
        self.width, self.height = s['width'] * 16, s['height'] * 16
        self.shape = (self.height, self.width)
        self.radius = radius
        size = s['collisionSize']
        coarse = np.array(s['collision'], np.uint8).reshape(self.height//size, self.width//size)
        blocked = np.repeat(np.repeat(coarse, size, 0), size, 1)
        self.open_door_mask=np.zeros(self.shape,np.uint8)
        if open_room_ids:
            actual_walls=np.zeros(self.shape,np.uint8)
            for surface in s['surfaces']:
                if surface['kind'] in ('wall','stairs','lift'):
                    actual_walls |= surface_mask(surface,self.shape)
            floors=np.zeros(self.shape,np.uint8)
            for surface in s['surfaces']:
                if surface['kind']=='floor':floors |= surface_mask(surface,self.shape)
            for door in s.get('doors',[]):
                if door['sourceId'] not in open_room_ids:continue
                # Open only source-surveyed jambs. Restore the real opening
                # hidden by the coarse closed-door grid, preserving wall solids.
                a=np.array([door['hinge']['x'],door['hinge']['y']])
                b=np.array([door['latch']['x'],door['latch']['y']])
                along=(b-a)/np.linalg.norm(b-a)
                normal=np.array([-along[1],along[0]])
                polygon=np.array([a+along*.5+normal*7,b-along*.5+normal*7,
                                  b-along*.5-normal*7,a+along*.5-normal*7])
                opening=np.zeros(self.shape,np.uint8)
                cv2.fillPoly(opening,[np.rint(polygon).astype(np.int32)],1)
                opening &= floors & (actual_walls==0).astype(np.uint8)
                self.open_door_mask |= opening
            blocked[self.open_door_mask!=0]=0
        for y, x, length in np.array(s['fixtureCollision']['runs']).reshape(-1, 3):
            blocked[y, x:x+length] = 1
        # Public corridors only: never open office rooms to manufacture a route.
        public = np.zeros(self.shape, np.uint8)
        for surface in s['surfaces']:
            if surface['kind'] == 'corridor': public |= surface_mask(surface, self.shape)
        if authorized_area is not None:
            # A user-drawn tour can explicitly enter selected rooms. Never
            # remove structural obstacles or create floor over a hole.
            floors=np.zeros(self.shape,np.uint8)
            for surface in s['surfaces']:
                if surface['kind']=='floor':floors |= surface_mask(surface,self.shape)
            public |= (authorized_area.astype(np.uint8) & floors)
        if open_room_ids:
            public |= self.open_door_mask
        for surface in s['surfaces']:
            if surface['kind'] in ('stairs', 'lift'):
                public[surface_mask(surface, self.shape) != 0] = 0
        self.obstacles = blocked
        self.free = ((blocked == 0) & (public != 0)).astype(np.uint8)
        self.clearance = cv2.distanceTransform(self.free, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        # Pixel edges and the robot's swept circular footprint are accounted for.
        self.safe = self.clearance >= radius * self.ppm + math.sqrt(0.5)
        self.origin = np.array([self.width / 2, self.height / 2])

    def world(self, point):
        p = (np.asarray(point, float) - self.origin) / self.ppm
        p[1] *= -1
        return p

    def pixel(self, point):
        return np.asarray(point, float) * [self.ppm, -self.ppm] + self.origin

    def nearest(self, point, mask=None):
        ys, xs = np.nonzero(self.safe if mask is None else mask)
        if not len(xs): raise ValueError('没有满足机器人尺寸的公共走廊')
        idx = np.argmin((xs-point[0])**2 + (ys-point[1])**2)
        return (int(xs[idx]), int(ys[idx]))

    def segment_safe(self, a, b):
        count = max(2, int(np.linalg.norm(np.asarray(b)-a) * 3) + 1)
        xy = np.rint(np.linspace(a, b, count)).astype(int)
        if np.any(xy < 0) or np.any(xy[:,0] >= self.width) or np.any(xy[:,1] >= self.height): return False
        return bool(self.safe[xy[:,1],xy[:,0]].all())

    def path(self, start, goal):
        if self.segment_safe(start,goal):
            return np.array([start,goal],float)
        start, goal = tuple(start), tuple(goal)
        if not self.segment_safe(start,start) or not self.segment_safe(goal,goal):
            raise ValueError('起点或终点没有足够的机器人通行空间')
        queue = [(0.0, start)]
        costs, previous = {start: 0.0}, {}
        while queue:
            _, p = heapq.heappop(queue)
            if p == goal: break
            for dx,dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
                q=(p[0]+dx,p[1]+dy)
                if not (0<=q[0]<self.width and 0<=q[1]<self.height and self.safe[q[1],q[0]]): continue
                if dx and dy and not self.segment_safe(p,q): continue
                new=costs[p]+math.hypot(dx,dy)*(1+1/max(0.2,self.clearance[q[1],q[0]]-self.radius*self.ppm))
                if new < costs.get(q, math.inf):
                    costs[q]=new;previous[q]=p
                    heapq.heappush(queue,(new+math.hypot(q[0]-goal[0],q[1]-goal[1]),q))
        if goal not in costs: raise ValueError('所选点之间没有满足机器人尺寸的通路')
        result=[goal]
        while result[-1]!=start: result.append(previous[result[-1]])
        result.reverse()
        # String pulling is permitted only after swept-footprint checks.
        simple=[result[0]]; i=0
        while i < len(result)-1:
            k=i+1
            for candidate in range(len(result)-1,i+1,-1):
                if self.segment_safe(result[i],result[candidate]):
                    k=candidate;break
            simple.append(result[k]);i=k
        return np.array(simple,float)

    def demo_route(self):
        # W1 is the lower wing; W4 is at the opposite end of the shared floor.
        region=self.safe.copy();region[:970]=False;region[:,880:]=False
        start=self.nearest((790,1140),region)
        count,labels=cv2.connectedComponents(region.astype(np.uint8),connectivity=4)
        component=labels==labels[start[1],start[0]]
        ys,xs=np.nonzero(component)
        # Pick a remote point in the same W1 public-corridor component.
        goal=(int(xs[np.argmin(xs)]),int(ys[np.argmin(xs)]))
        route=self.path(start,goal)
        return route


def color(hex_value):
    return [int(hex_value[i:i+2],16)/255 for i in (1,3,5)] + [1]


def extruded_mesh(polygons, nav, bottom, top):
    vertices, faces=[],[]
    for polygon in polygons:
        rings=[]
        for ring in polygon:
            coords=np.array([[p['x'],p['y']] for p in ring],float)
            if len(coords)>1 and np.allclose(coords[0],coords[-1]):coords=coords[:-1]
            if len(coords)>=3:rings.append(coords)
        if not rings:continue
        points=np.vstack(rings)
        tri=mapbox_earcut.triangulate_float64(points,np.cumsum([len(r) for r in rings],dtype=np.uint32)).reshape(-1,3)
        offset=len(vertices); n=len(points)
        xy=np.array([nav.world(p) for p in points])
        vertices += [[x,y,bottom] for x,y in xy] + [[x,y,top] for x,y in xy]
        # y inversion reverses orientation; top triangles face upwards.
        for t in tri:
            faces.append((offset+t[[0,2,1]]+n).tolist())
            faces.append((offset+t).tolist())
        ring_offset=0
        for ring in rings:
            for i in range(len(ring)):
                a=offset+ring_offset+i;b=offset+ring_offset+(i+1)%len(ring)
                faces += [[a,b,b+n],[a,b+n,a+n]]
            ring_offset+=len(ring)
    return vertices,faces


def merged_rectangles(mask):
    active={}; result=[]
    for y,row in enumerate(mask):
        edges=np.diff(np.r_[0,row.astype(np.int8),0])
        runs=list(zip(np.flatnonzero(edges==1),np.flatnonzero(edges==-1)))
        next_active={}
        for run in runs:
            if run in active:
                x0,y0,x1,h=active[run];next_active[run]=(x0,y0,x1,h+1)
            else:next_active[run]=(run[0],y,run[1],1)
        result += [rect for run,rect in active.items() if run not in next_active]
        active=next_active
    result+=active.values()
    return result


def export_model(nav, route, output=OUTPUT, clip_region=None, stops=None):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    if clip_region is not None:
        from shapely.geometry import Polygon, LineString
    tree=ET.parse(MODEL);root=tree.getroot()
    for include in root.iter('include'):
        include.set('file',str((MODEL.parent/include.get('file')).resolve()))
    assets=root.find('asset');world=root.find('worldbody')
    world.remove(world.find("geom[@name='floor']"))
    # Dark neutral apron, metric floor geometry retained separately.
    ET.SubElement(world,'geom',name='background',type='plane',size='0 0 .1',rgba='.10 .14 .17 1',pos='0 0 -.06',contype='0',conaffinity='0')
    headlight=root.find('visual/headlight')
    headlight.set('ambient','.22 .22 .22');headlight.set('diffuse','.35 .35 .35');headlight.set('specular','.05 .05 .05')
    for i,light in enumerate(world.findall('light')):
        light.set('diffuse','.35 .35 .35' if i==0 else '.15 .15 .15')
        light.set('ambient','0 0 0');light.set('specular','0 0 0')
    levels={'floor':(-.04,0),'room':(.002,.012),'corridor':(.014,.022),'wall':(.02,.85),'stairs':(.01,.24),'lift':(.01,.3),'detail':(.02,.3)}
    mesh_count=0
    for i,surface in enumerate(nav.scene['surfaces']):
        if surface['kind'] not in levels:continue
        polygons=surface['polygons']
        if surface.get('line'):
            line=surface['line'];polygons=[]
            for a,b in zip(line,line[1:]):
                a=np.array([a['x'],a['y']]);b=np.array([b['x'],b['y']])
                delta=b-a;length=np.linalg.norm(delta)
                if length<1e-6:continue
                normal=np.array([-delta[1],delta[0]])/length*surface.get('strokeWidth',4)/2
                polygons.append([[{'x':float(p[0]),'y':float(p[1])} for p in [a+normal,b+normal,b-normal,a-normal]]])
        if clip_region is not None:
            clipped=[]
            for polygon in polygons:
                rings=[[(p['x'],p['y']) for p in ring] for ring in polygon]
                if not rings or len(rings[0])<3:continue
                shape=Polygon(rings[0],rings[1:]).buffer(0).intersection(clip_region)
                parts=list(shape.geoms) if hasattr(shape,'geoms') else [shape]
                for part in parts:
                    if part.geom_type=='Polygon' and part.area>.01:
                        clipped.append([[{'x':float(x),'y':float(y)} for x,y in ring.coords] for ring in [part.exterior,*part.interiors]])
            polygons=clipped
        if not polygons:continue
        low,high=levels[surface['kind']]
        vertices,faces=extruded_mesh(polygons,nav,low,high)
        if not faces:continue
        name=f'map_surface_{i}'
        ET.SubElement(assets,'mesh',name=name,vertex=' '.join(f'{v:.6f}' for row in vertices for v in row),face=' '.join(str(v) for row in faces for v in row))
        rgba=color(surface['color'])
        if surface['kind']=='corridor':rgba=[.43,.59,.60,1]
        if surface['kind']=='wall':rgba=[.62,.70,.73,1]
        ET.SubElement(world,'geom',name=name,type='mesh',mesh=name,rgba=' '.join(map(str,rgba)),contype='0',conaffinity='0',group='0')
        mesh_count+=1
    # Collision boxes are exact rectangular unions of the source structural grid.
    size=nav.scene['collisionSize']
    coarse=np.array(nav.scene['collision'],np.uint8).reshape(nav.height//size,nav.width//size)
    collision_unit=size
    if nav.open_door_mask.any():
        # Preserve fine jamb geometry in opened doors rather than exporting a
        # coarse solid wall over a validated navigation path.
        coarse=np.repeat(np.repeat(coarse,size,0),size,1)
        coarse[nav.open_door_mask!=0]=0
        collision_unit=1
    size=collision_unit
    rects=merged_rectangles(coarse)
    for i,(x0,y0,x1,h) in enumerate(rects):
        if clip_region is not None:
            from shapely.geometry import box
            if not clip_region.intersects(box(x0*size,y0*size,x1*size,(y0+h)*size)):continue
        center=nav.world(((x0+x1)*size/2,(y0+h/2)*size))
        ET.SubElement(world,'geom',name=f'map_obstacle_{i}',type='box',
                      pos=f'{center[0]} {center[1]} .5',size=f'{(x1-x0)*size/nav.ppm/2} {h*size/nav.ppm/2} .5',
                      rgba='0 0 0 0',contype='1',conaffinity='1',group='3')
    base=world.find("body[@name='chassis_base']")
    point=nav.world(route[0])
    delta=nav.world(route[1])-point
    yaw=math.atan2(delta[1],delta[0])
    base.set('pos',f'{point[0]} {point[1]} .097');base.set('euler',f'0 0 {yaw}')
    ET.SubElement(base,'geom',name='navigation_footprint',type='cylinder',size='.39 .1',pos='0 0 .1',
                  rgba='0 0 0 0',density='0',contype='1',conaffinity='1',group='3')
    for i,(a,b) in enumerate(zip(route,route[1:])):
        a=nav.world(a);b=nav.world(b)
        ET.SubElement(world,'geom',name=f'route_{i}',type='capsule',size='.035',
                      fromto=f'{a[0]} {a[1]} .06 {b[0]} {b[1]} .06',rgba='1 .13 .20 1' if stops else '1 .56 .12 1',contype='0',conaffinity='0')
    for stop in stops or []:
        xy=nav.world(stop['position_px'])
        ET.SubElement(world,'geom',name=f"stop_{stop['id']}",type='cylinder',size='.26 .015',
                      pos=f'{xy[0]} {xy[1]} .045',rgba='1 .82 .08 1',contype='0',conaffinity='0')
        ET.SubElement(world,'site',name=stop['id'],pos=f'{xy[0]} {xy[1]} .12',size='.01',rgba='1 .82 .08 0')
    visual=root.find('visual');ET.SubElement(visual,'global',offwidth='1280',offheight='960')
    root.find('option').set('timestep','.01')
    tree.write(output/'scene.xml',encoding='utf-8',xml_declaration=True)
    info={'scene_id':nav.scene['id'],'floor':nav.scene['floor'],'pixels_per_meter':nav.ppm,
          'radius_m':nav.radius,'route_pixels':route.tolist(),'route_meters':[nav.world(p).tolist() for p in route],
          'length_m':float(np.linalg.norm(np.diff(route,axis=0),axis=1).sum()/nav.ppm),
          'visual_meshes':mesh_count,'structural_collision_boxes':len(rects),'floor_origin_pixels':nav.origin.tolist()}
    if stops:info['stops']=stops
    (output/'route.json').write_text(json.dumps(info,ensure_ascii=False,indent=2))
    return output/'scene.xml',info


if __name__=='__main__':
    nav=FloorNavigation();route=nav.demo_route();path,info=export_model(nav,route)
    print('Scene:',info['scene_id'],'route:',round(info['length_m'],2),'m;',len(route),'points;',info['visual_meshes'],'visual meshes')
    im=cv2.imread(str(SOURCE/'public/maps/floor-west-f6.png'))
    points=np.rint(route*3).astype(np.int32)
    cv2.polylines(im,[points],False,(40,170,255),6)
    for p in points:cv2.circle(im,tuple(p),6,(20,20,240),-1)
    cv2.imwrite(str(OUTPUT/'route_preview.png'),im)
    print('MODEL:',path)
