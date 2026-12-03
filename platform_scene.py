"""Smooth vector and mesh assets from the same MuJoCo physical scene."""
import numpy as np
import mujoco


def export_scene(drive,tour):
    m,d=drive.model,drive.data;mujoco.mj_forward(m,d)
    meshes={};geometries=[];dynamic=[]
    for i in range(m.ngeom):
        name=mujoco.mj_id2name(m,mujoco.mjtObj.mjOBJ_GEOM,i) or ''
        material=int(m.geom_matid[i])
        rgba=m.mat_rgba[material].copy() if material>=0 else m.geom_rgba[i].copy()
        if rgba[3]<.01 or name=='background':continue
        typ=int(m.geom_type[i]);mesh=int(m.geom_dataid[i]) if typ==mujoco.mjtGeom.mjGEOM_MESH else -1
        if mesh>=0 and str(mesh) not in meshes:
            va=int(m.mesh_vertadr[mesh]);vn=int(m.mesh_vertnum[mesh]);fa=int(m.mesh_faceadr[mesh]);fn=int(m.mesh_facenum[mesh])
            meshes[str(mesh)]={'vertices':np.round(m.mesh_vert[va:va+vn],6).ravel().tolist(),
                              'indices':m.mesh_face[fa:fa+fn].ravel().tolist()}
        moving=int(m.geom_bodyid[i])!=0
        geometries.append({'id':i,'name':name,'type':typ,'mesh':mesh,'size':m.geom_size[i].tolist(),
            'rgba':rgba.tolist(),'position':d.geom_xpos[i].tolist(),'matrix':d.geom_xmat[i].tolist(),'dynamic':moving})
        if moving:dynamic.append(i)
    nav=tour['nav']
    return {'meshes':meshes,'geometries':geometries,'dynamic_ids':dynamic,'route':drive.route.tolist(),
            'stops':[dict(s,world=nav.world(s['position_px']).tolist()) for s in tour['stops']],
            'bounds':list(tour['region'].bounds),'pixels_per_meter':nav.ppm,
            'origin_pixels':nav.origin.tolist(),'map_floor':tour['nav'].scene['floor']['name']}


def vector_map(tour):
    nav=tour['nav'];region=tour['region'];parts=[]
    for s in nav.scene['surfaces']:
        if s['kind'] not in ('floor','room','corridor','wall'):continue
        if s.get('line'):continue
        from shapely.geometry import Polygon
        for polygon in s['polygons']:
            rings=[[(p['x'],p['y']) for p in ring] for ring in polygon]
            if not rings or len(rings[0])<3:continue
            shape=Polygon(rings[0],rings[1:]).buffer(0).intersection(region)
            for p in list(shape.geoms) if hasattr(shape,'geoms') else [shape]:
                if p.geom_type!='Polygon' or p.is_empty:continue
                path=' '.join('M '+' L '.join(f'{x:.3f},{y:.3f}' for x,y in ring.coords)+' Z' for ring in [p.exterior,*p.interiors])
                colors={'floor':'#e9eef3','room':'#dce5e9','corridor':'#f8fbfd','wall':'#9baeb8'}
                parts.append(f'<path d="{path}" fill="{colors[s["kind"]]}" fill-rule="evenodd"/>')
    path=' '.join(f'{p[0]:.4f},{p[1]:.4f}' for p in tour['route'])
    parts.append(f'<polyline points="{path}" fill="none" stroke="#ed786c" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>')
    for stop in tour['stops']:
        x,y=stop['position_px'];sid=stop['id']
        parts.append(f'<g class="map-stop" data-stop="{sid}"><circle cx="{x}" cy="{y}" r="5.5" fill="#f4b74e" stroke="white" stroke-width="1.8"/><text x="{x+8}" y="{y+3}" font-size="10" font-family="sans-serif" font-weight="700" fill="#314651">{sid}</text></g>')
    return {'paths':''.join(parts),'viewbox':list(region.bounds)}
