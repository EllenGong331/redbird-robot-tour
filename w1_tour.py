"""Compile the user's annotated W1 crop, route and six interaction stops."""
import json
from pathlib import Path
import cv2
import numpy as np
from shapely.geometry import Polygon

from follow_sim import ROOT
from w1_map import FloorNavigation, SOURCE, surface_mask, export_model

SPEC=ROOT/'routes/w1_user_tour.json'
TOUR_OUTPUT=ROOT/'outputs/w1_tour'


def prepare_tour(radius=.46,export=True):
    spec=json.loads(SPEC.read_text())
    station_path=ROOT/'exhibits/tour/stations.json'
    station_info={s['id']:s for s in json.loads(station_path.read_text())} if station_path.exists() else {}
    base=FloorNavigation(radius=radius)
    scale=np.array([base.width,base.height])/spec['annotation_size']
    region=Polygon(np.array(spec['crop_outline'])*scale).buffer(8)
    area=np.zeros(base.shape,np.uint8)
    # Only the two explicitly drawn rooms and a narrow band along the sketch
    # receive additional authorisation; walls and fixtures remain blocked.
    for surface in base.scene['surfaces']:
        if surface['sourceId'] in spec['authorized_rooms']:
            area |= surface_mask(surface,base.shape)
    raw=np.array([a['point'] for a in spec['anchors']])*scale
    cv2.polylines(area,[np.rint(raw).astype(np.int32)],False,1,18)
    crop_mask=np.zeros(base.shape,np.uint8)
    cv2.fillPoly(crop_mask,[np.rint(np.array(region.exterior.coords)).astype(np.int32)],1)
    area &= crop_mask
    nav=FloorNavigation(radius=radius,authorized_area=area,open_room_ids=spec['authorized_rooms'])
    nav.safe &= crop_mask.astype(bool)
    # Every anchor is kept in order, including retracing each branch.
    anchors=[]
    for item,requested in zip(spec['anchors'],raw):
        reference=item.get('position_px')
        if reference is not None:
            if not nav.segment_safe(reference,reference):
                raise ValueError(f'走廊直线参考点不满足通行空间：{reference}')
            p=reference
        else:p=nav.nearest(requested)
        shift=np.linalg.norm(np.asarray(p)-requested)/nav.ppm
        if shift>2.0:raise ValueError(f'标注 {item} 距离可通行区域 {shift:.2f} 米，需要核对门洞')
        anchors.append(dict(item,requested_px=requested.tolist(),position_px=list(p),snap_m=float(shift)))
    route=[anchors[0]['position_px']];stops=[]
    for previous,current in zip(anchors,anchors[1:]):
        try:
            a,b=previous['position_px'],current['position_px']
            if nav.segment_safe(a,b):part=np.array([a,b],float)
            else:
                part=nav.path(nav.nearest(a),nav.nearest(b))
                adjusted=part.copy();adjusted[0]=a;adjusted[-1]=b
                if all(nav.segment_safe(x,y) for x,y in zip(adjusted,adjusted[1:])):part=adjusted
                else:part=np.vstack([a,part,b])
        except ValueError as exc:
            raise ValueError(f"路线不连通：{previous['point']} {previous['position_px']} → {current['point']} {current['position_px']}") from exc
        if np.linalg.norm(part[-1]-part[0])>0:route.extend(part[1:].tolist())
        if 'stop' in current:
            details=station_info.get(current['stop'],{})
            stops.append({'id':current['stop'],'name':details.get('title','交互点 '+current['stop']),
                          'route_index':len(route)-1,'position_px':current['position_px'],
                          'requested_px':current['requested_px'],'snap_m':current['snap_m'],
                          'knowledge_file':'exhibits/tour/'+details['knowledge_file'] if details else None})
    route=np.array(route,float)
    result={'spec':spec,'nav':nav,'route':route,'stops':stops,'region':region,'anchors':anchors}
    if export:
        path,info=export_model(nav,route,output=TOUR_OUTPUT,clip_region=region,stops=stops)
        result.update(model_path=path,info=info)
        render_plan(result)
        (TOUR_OUTPUT/'anchor_audit.json').write_text(json.dumps(anchors,ensure_ascii=False,indent=2))
    return result


def render_plan(tour):
    nav=tour['nav'];region=tour['region'];route=tour['route'];stops=tour['stops']
    image=cv2.imread(str(SOURCE/'public/maps/floor-west-f6.png'))
    density=3
    mask=np.zeros(image.shape[:2],np.uint8)
    cv2.fillPoly(mask,[np.rint(np.array(region.exterior.coords)*density).astype(np.int32)],255)
    background=np.full_like(image,242)
    background[mask!=0]=image[mask!=0]
    image=background
    points=np.rint(route*density).astype(np.int32)
    cv2.polylines(image,[points],False,(65,65,235),5,cv2.LINE_AA)
    # Direction arrows are spaced by travelled distance, preserving branch returns.
    distance=0
    for a,b in zip(points,points[1:]):
        length=np.linalg.norm(b-a);distance+=length
        if distance>110 and length>10:
            p=a+(b-a)*.4;q=a+(b-a)*.7
            cv2.arrowedLine(image,tuple(p.astype(int)),tuple(q.astype(int)),(40,40,230),4,cv2.LINE_AA,tipLength=.35)
            distance=0
    for stop in stops:
        p=np.rint(np.array(stop['position_px'])*density).astype(int)
        requested=np.rint(np.array(stop['requested_px'])*density).astype(int)
        cv2.line(image,tuple(p),tuple(requested),(0,140,220),2)
        cv2.circle(image,tuple(p),14,(20,225,255),-1,cv2.LINE_AA)
        cv2.circle(image,tuple(p),14,(0,80,100),2,cv2.LINE_AA)
        cv2.rectangle(image,tuple(p+[14,-38]),tuple(p+[88,-5]),(250,250,250),-1)
        cv2.putText(image,stop['id'],tuple(p+[20,-13]),cv2.FONT_HERSHEY_SIMPLEX,.8,(30,40,50),2,cv2.LINE_AA)
    for name,p in [('S',points[0]),('E',points[-1])]:
        cv2.circle(image,tuple(p),14,(80,180,30) if name=='S' else (180,100,30),-1)
        cv2.putText(image,name,tuple(p+[20,0]),cv2.FONT_HERSHEY_SIMPLEX,.9,(20,20,20),3,cv2.LINE_AA)
    x0,y0,x1,y1=region.bounds
    bounds=[max(0,int(x0*density)-12),max(0,int(y0*density)-12),min(image.shape[1],int(x1*density)+12),min(image.shape[0],int(y1*density)+12)]
    crop=image[bounds[1]:bounds[3],bounds[0]:bounds[2]]
    cv2.imwrite(str(TOUR_OUTPUT/'tour_plan.png'),crop)
    clean=cv2.imread(str(SOURCE/'public/maps/floor-west-f6.png'))
    clean[mask==0]=242
    cv2.imwrite(str(TOUR_OUTPUT/'map_crop.png'),clean[bounds[1]:bounds[3],bounds[0]:bounds[2]])
    (TOUR_OUTPUT/'image_transform.json').write_text(json.dumps({'source_pixels_per_logical_pixel':3,'source_crop_pixels':bounds,
        'scene_id':nav.scene['id'],'floor_origin_pixels':nav.origin.tolist(),'pixels_per_meter':nav.ppm},indent=2))


if __name__=='__main__':
    t=prepare_tour()
    print('route',round(t['info']['length_m'],2),'m',len(t['route']),'nodes')
    for s in t['stops']:print(s['id'],s['position_px'],'snap',round(s['snap_m'],2),'m','index',s['route_index'])
