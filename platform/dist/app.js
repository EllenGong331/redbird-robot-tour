import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const $=s=>document.querySelector(s),icon=(name)=>`<svg><use href="#i-${name}"/></svg>`;
// Keep the controls outside the clipped WebGL card at every viewport size.
const tourControls=$('.scene-footer');
tourControls.classList.add('panel','tour-control-panel');
tourControls.setAttribute('aria-label','导览行走控制');
$('.center-column').prepend(tourControls);
let latest=null,sceneData=null,follow=true,selected=null,journalSignature='[]',mic=true,toastTimer,sessionReady=false;
const phaseLabels={paused:'导览已暂停',moving:'沿路线前进',waiting:'等待参访者',interacting:'已到达讲解点',finished:'本次导览结束',error:'机器人已停车'};
const speechLabels={cruising:'前往讲解点',generating:'正在生成讲解与动作',synthesizing:'正在准备语音',speaking:'正在讲解 · 可以说话打断',interrupting:'讲解已暂停 · 正在听你说',listening:'正在聆听你的问题',transcribing:'正在识别你的要求',error:'交互暂停 · 等待重试',depart_ready:'本站交互已结束'};
function toast(text){$('#toast').textContent=text;$('#toast').classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('visible'),3500)}
async function action(name,data={}){if(name!=='restart'&&!sessionReady){toast('正在准备从起点开始的新导览');return {ok:false}}try{const res=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:name,...data})});const r=await res.json();if(!r.ok)toast('请等待当前讲解结束后再操作');return r}catch{toast('与本机导览服务的连接已断开');return {ok:false}}}
$('#play-tour').onclick=()=>action('toggle_pause');
$('#next-stop').onclick=()=>action('continue');
$('#replay').onclick=()=>action('replay');
$('#retry').onclick=()=>action('retry');
$('#speaker-test').onclick=async()=>{const r=await action('speaker_test');if(r.ok)toast('即将通过电脑扬声器播放测试语音')};
$('#mic-toggle').onclick=()=>action('microphone',{enabled:!mic});
$('#camera-toggle').onclick=()=>$('#camera-card').classList.toggle('hide');
$('#question-form').onsubmit=async e=>{e.preventDefault();const text=$('#question').value.trim();if(!text)return;const r=await action('question',{text});if(r.ok)$('#question').value=''};
$('#question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('#question-form').requestSubmit()}};

const host=$('#viewport');
const renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,powerPreference:'high-performance'});
renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,2));
renderer.setClearColor('#e9f0f4');renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;
renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.2;
renderer.domElement.setAttribute('aria-label','MuJoCo 机器人与 W1 六楼实时三维场景');host.prepend(renderer.domElement);
const scene=new THREE.Scene();scene.fog=new THREE.Fog('#e9f0f4',160,380);
const camera=new THREE.PerspectiveCamera(42,1,.05,600);camera.up.set(0,0,1);camera.position.set(43,-79,9);
const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.dampingFactor=.09;
controls.minDistance=3;controls.maxDistance=240;controls.minPolarAngle=.08;controls.maxPolarAngle=Math.PI*.48;controls.target.set(35,-60,.7);
controls.addEventListener('start',()=>{follow=false;setViewButton()});
scene.add(new THREE.HemisphereLight(0xffffff,0x8da5b7,2.3));
const sun=new THREE.DirectionalLight(0xfff7eb,3);sun.position.set(15,-25,75);sun.castShadow=true;
sun.shadow.mapSize.set(2048,2048);sun.shadow.camera.left=-90;sun.shadow.camera.right=90;sun.shadow.camera.top=70;sun.shadow.camera.bottom=-100;
sun.shadow.camera.near=1;sun.shadow.camera.far=160;sun.shadow.normalBias=.10;sun.shadow.bias=-.001;sun.shadow.radius=4;scene.add(sun);
const fill=new THREE.DirectionalLight(0xd3e9ff,1.2);fill.position.set(-35,30,40);scene.add(fill);
const floor=new THREE.Mesh(new THREE.PlaneGeometry(280,250),new THREE.MeshStandardMaterial({color:'#e7eef3',roughness:1}));floor.position.set(0,-60,-.13);floor.receiveShadow=true;scene.add(floor);
const objects=new Map(),targets=new Map(),geometries=new Map();
const robotBeacon=new THREE.Mesh(new THREE.SphereGeometry(.065,20,16),new THREE.MeshStandardMaterial({color:'#36b8ac',emissive:'#1c7770',emissiveIntensity:.4}));scene.add(robotBeacon);
const robotHalo=new THREE.Mesh(new THREE.RingGeometry(.5,.57,64),new THREE.MeshBasicMaterial({color:'#24a79e',transparent:true,opacity:.75,side:THREE.DoubleSide}));robotHalo.position.z=.035;scene.add(robotHalo);
const rotation=new THREE.Matrix4(),quat=new THREE.Quaternion();
function orientation(values){rotation.set(values[0],values[1],values[2],0,values[3],values[4],values[5],0,values[6],values[7],values[8],0,0,0,0,1);return quat.setFromRotationMatrix(rotation).clone()}
function materialFor(g){let color=new THREE.Color(g.rgba[0],g.rgba[1],g.rgba[2]);if(!g.dynamic&&g.name.startsWith('map_surface_')){const luminance=(g.rgba[0]+g.rgba[1]+g.rgba[2])/3;if(g.size[2]>.3)color.set('#aebfc8');else if(luminance>.78)color.set('#f0f3f3');else color.lerp(new THREE.Color('#c6d7df'),.55)}if(g.name.startsWith('route_'))color.set('#ee776b');if(g.name.startsWith('stop_'))color.set('#efb34e');return new THREE.MeshStandardMaterial({color,roughness:g.dynamic?.48:.9,metalness:g.dynamic?.08:0,side:THREE.DoubleSide})}
function basicGeometry(g){let geometry;if(g.type===6)geometry=new THREE.BoxGeometry(...g.size.map(v=>v*2));else if(g.type===5){geometry=new THREE.CylinderGeometry(g.size[0],g.size[0],g.size[1]*2,28);geometry.rotateX(Math.PI/2)}else if(g.type===3){geometry=new THREE.CapsuleGeometry(Math.max(.04,g.size[0]),g.size[1]*2,5,12);geometry.rotateX(Math.PI/2)}else if(g.type===2)geometry=new THREE.SphereGeometry(g.size[0],20,16);return geometry}
function labelSprite(text){const cv=document.createElement('canvas');cv.width=256;cv.height=128;const ctx=cv.getContext('2d');ctx.fillStyle='rgba(255,255,255,.97)';ctx.beginPath();ctx.roundRect(12,18,232,92,24);ctx.fill();ctx.strokeStyle='#d4e2e9';ctx.lineWidth=3;ctx.stroke();ctx.fillStyle='#435965';ctx.font='600 56px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(text,128,66);const texture=new THREE.CanvasTexture(cv);texture.colorSpace=THREE.SRGBColorSpace;texture.anisotropy=8;const material=new THREE.SpriteMaterial({map:texture,depthTest:false,transparent:true});const sprite=new THREE.Sprite(material);sprite.scale.set(1.35,.675,1);sprite.renderOrder=20;return sprite}
function worldCenter(){const b=sceneData.bounds,o=sceneData.origin_pixels,p=sceneData.pixels_per_meter;return new THREE.Vector3(((b[0]+b[2])/2-o[0])/p,-((b[1]+b[3])/2-o[1])/p,0)}
function setViewButton(){$('#follow-view').classList.toggle('selected',follow);$('#overview').classList.toggle('selected',!follow)}
function focusStop(id){selected=id;const stop=sceneData.stops.find(s=>s.id===id);if(!stop)return;follow=false;setViewButton();controls.target.set(...stop.world,.4);camera.position.set(stop.world[0]+3,stop.world[1]-4.5,3.8);$('#scene-title').textContent=id+' · '+stop.name}
$('#follow-view').onclick=()=>{follow=true;selected=null;setViewButton();if(latest){const p=new THREE.Vector3(...latest.robot_position);controls.target.copy(p).add(new THREE.Vector3(0,0,.55));camera.position.copy(p).add(new THREE.Vector3(3,-4.5,3.8))}};
$('#overview').onclick=()=>{follow=false;selected=null;setViewButton();const p=worldCenter();controls.target.copy(p);camera.position.copy(p).add(new THREE.Vector3(30,-75,120));$('#scene-title').textContent='W1 六楼 · 路线全景'};

async function loadScene(){try{const response=await fetch('/api/scene');sceneData=await response.json();for(const [id,data] of Object.entries(sceneData.meshes)){const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(data.vertices,3));geometry.setIndex(data.indices);geometry.computeVertexNormals();geometries.set(Number(id),geometry)}for(const g of sceneData.geometries){const geometry=g.mesh>=0?geometries.get(g.mesh):basicGeometry(g);if(!geometry)continue;const mesh=new THREE.Mesh(geometry,materialFor(g));mesh.position.fromArray(g.position);mesh.quaternion.copy(orientation(g.matrix));mesh.castShadow=true;mesh.receiveShadow=true;scene.add(mesh);objects.set(g.id,mesh)}for(const s of sceneData.stops){const label=labelSprite(s.id);label.position.set(...s.world,1.25);scene.add(label)}buildItinerary();buildMap();$('#loading').remove();await poll();if(latest){const p=new THREE.Vector3(...latest.robot_position);controls.target.copy(p).add(new THREE.Vector3(0,0,.5));camera.position.copy(p).add(new THREE.Vector3(3,-4.5,3.8))}}catch(e){$('#loading').textContent='场景加载失败，请刷新后重试';console.error(e)}}
function buildItinerary(){const list=$('#station-list');for(const [index,s]of sceneData.stops.entries()){const li=document.createElement('li');li.className='station';li.dataset.id=s.id;li.tabIndex=0;li.setAttribute('role','button');li.setAttribute('aria-label','查看'+s.id+' '+s.name);const n=document.createElement('span');n.className='station-number';n.textContent=s.id;const text=document.createElement('div'),title=document.createElement('strong'),desc=document.createElement('span');title.textContent=s.name;desc.className='description';desc.textContent=index===2?'科研案例 · 暂为演示':'讲解与自由问答';text.append(title,desc);li.append(n,text);li.onclick=()=>focusStop(s.id);li.onkeydown=e=>{if(e.key==='Enter')focusStop(s.id)};list.append(li)}}
let robotMarker;
function buildMap(){const svg=$('#mini-map'),b=sceneData.map.viewbox;svg.setAttribute('viewBox',`${b[0]-5} ${b[1]-5} ${b[2]-b[0]+10} ${b[3]-b[1]+10}`);svg.innerHTML=sceneData.map.paths;svg.querySelectorAll('text').forEach(t=>t.setAttribute('font-size','48'));svg.querySelectorAll('circle').forEach(c=>{c.setAttribute('r','15');c.setAttribute('stroke-width','5')});robotMarker=document.createElementNS('http://www.w3.org/2000/svg','g');robotMarker.innerHTML='<circle r="19" fill="#25a7a3" stroke="white" stroke-width="6"/><path d="M0,-10 L8,8 0,4 -8,8Z" fill="white"/>';svg.append(robotMarker);svg.querySelectorAll('.map-stop').forEach(g=>{g.style.cursor='pointer';g.onclick=()=>focusStop(g.dataset.stop)})}
function setText(selector,text){const el=$(selector);if(el.textContent!==text)el.textContent=text}
function updateUI(s){latest=s;const d=s.dialogue,a=s.audio;$('#connection').textContent='机器人已连接';$('#connection').classList.remove('offline');setText('#model-name',s.model);setText('#route-length',s.route_length_m.toFixed(1));setText('#completion',s.completed_stops.length+' / 6');$('#progress-fill').style.width=(s.completed_stops.length/6*100)+'%';
for(const el of document.querySelectorAll('.station')){const active=el.dataset.id===s.active_stop,done=s.completed_stops.includes(el.dataset.id);el.classList.toggle('active',active);el.classList.toggle('done',done);el.querySelector('.station-number').innerHTML=done?icon('check'):el.dataset.id;if(active)el.querySelector('.description').textContent=speechLabels[d.phase]||'到点停车';else if(done)el.querySelector('.description').textContent='本站参观已完成'}
setText('#robot-state',phaseLabels[s.phase]||s.phase);$('#play-tour').innerHTML=icon(s.paused?'play':'pause')+`<span>${s.paused?'开始导览':'暂停行走'}</span>`;const topic=s.active_stop?sceneData.stops.find(x=>x.id===s.active_stop):null;setText('#position-title',topic?`${topic.id} · ${topic.name}`:(s.phase==='finished'?'本次导览已结束':'沿指定路线行走'));setText('#position-subtitle',s.paused?'点击开始，进入语音导览':(s.active_stop?'底盘保持停车，讲解结束后可继续提问':`本次已行走 ${s.distance_m.toFixed(1)} 米`));if(follow&&!selected)setText('#scene-title',topic?topic.id+' · '+topic.name:'W1 六楼 · 三维导览');
if(s.paused&&!topic&&s.distance_m===0&&s.completed_stops.length===0){setText('#position-title','路线起点 · 准备出发');setText('#position-subtitle','点击开始，走到 P1 后开始讲解')}
const canAsk=Boolean(s.active_stop)&&!['cruising','depart_ready'].includes(d.phase);$('#next-stop').disabled=!canAsk;$('#send-question').disabled=!canAsk;$('#replay').disabled=!['listening','error'].includes(d.phase);$('#retry').hidden=d.phase!=='error';$('#dialogue-phase').className='dialogue-phase '+d.phase;setText('#dialogue-phase b',s.paused?'导览准备就绪':(speechLabels[d.phase]||'前往讲解点'));setText('#dialogue-station',topic?topic.id+' · '+topic.name:'到站后自动开始讲解');setText('#composer-hint',canAsk?'可随时输入要求，按 Enter 打断':'到讲解点后可以提问或打断');
const caption=$('#current-caption');caption.hidden=!d.speech||s.paused;setText('#current-caption p',d.error?d.speech+' '+d.error:d.speech);const signature=JSON.stringify(s.journal.map(x=>[x.role,x.text,x.time]));if(signature!==journalSignature){journalSignature=signature;const container=$('#messages');const nearBottom=container.scrollHeight-container.scrollTop-container.clientHeight<90;container.replaceChildren();for(const item of s.journal){const div=document.createElement('div');div.className='message '+(item.role==='visitor'?'visitor':'robot');const sender=document.createElement('div');sender.className='sender';sender.textContent=item.role==='visitor'?'你':`红鸟机器人 · ${item.station}`;const bubble=document.createElement('div');bubble.className='bubble';bubble.textContent=item.text;div.append(sender,bubble);container.append(div)}if(nearBottom||s.journal.length<3)container.scrollTop=container.scrollHeight}
mic=a.microphone_enabled;$('#mic-toggle').setAttribute('aria-checked',String(mic));setText('#microphone-label',mic?'已开启':'已关闭');setText('#speaker-volume',a.speaker_muted?'已静音':`${a.speaker_volume??0}%`);setText('#speaker-name',a.speaker||'未连接');setText('#microphone-name',a.microphone||'未连接');$('#mic-level').style.width=(a.level*100)+'%';setText('#voice-status',!a.available?'设备未连接':d.voice_interruptions&&mic?'语音打断已开启':d.phase==='listening'&&mic?'正在聆听':'设备已连接');setText('#voice-instruction',d.voice_interruptions?'讲解时也可直接说“简短讲一下”或“去下一个点”':'讲解结束后，直接说出你的问题');setText('#device-message',d.voice_error||a.test_message||(d.voice_interruptions?'已连接回声消除，支持边讲边听。':'音频由这台电脑的扬声器和麦克风处理。'));$('#speaker-test').disabled=a.test_state==='testing'||!['cruising','listening','error'].includes(d.phase);
const widths=s.camera.face_widths_px||[],ratio=widths.length?Math.max(...widths)/640:0;setText('#camera-text',s.camera.state==='stale'?'摄像头信号未更新':(widths.length?`已检测到访客 · 脸宽 ${(ratio*100).toFixed(0)}%`:'等待参访者进入画面'));if(robotMarker)robotMarker.setAttribute('transform',`translate(${s.robot_pixels[0]},${s.robot_pixels[1]}) rotate(${-s.robot_heading*180/Math.PI+90})`);
for(const g of s.geometries){const obj=objects.get(g.id);if(obj)targets.set(g.id,{p:new THREE.Vector3(...g.p),q:orientation(g.r)})}robotBeacon.position.set(s.robot_position[0],s.robot_position[1],2.0);robotHalo.position.set(s.robot_position[0],s.robot_position[1],.035);const color=d.phase==='listening'?'#45b5d8':d.phase==='speaking'?'#9285cd':s.can_move?'#35b7a6':s.active_stop?'#eab54e':'#aab8c3';robotBeacon.material.color.set(color);robotHalo.material.color.set(color)}
let polling=false;
async function poll(){if(polling)return;polling=true;try{const r=await fetch('/api/state');if(!r.ok)throw Error('offline');const s=await r.json();if(sceneData)updateUI(s)}catch{$('#connection').textContent='正在重新连接';$('#connection').classList.add('offline')}finally{polling=false}}
setInterval(poll,220);setInterval(()=>{if(!$('#camera-card').classList.contains('hide'))$('#camera-preview').src='/api/camera?t='+Date.now()},500);
const resize=new ResizeObserver(()=>{const w=host.clientWidth,h=host.clientHeight;renderer.setSize(w,h);camera.aspect=w/h;camera.updateProjectionMatrix()});resize.observe(host);
const lastFollow=new THREE.Vector3();let initialFollow=false;
function frame(){requestAnimationFrame(frame);for(const [id,t]of targets){const obj=objects.get(id);obj.position.lerp(t.p,.3);obj.quaternion.slerp(t.q,.3)}if(latest&&follow){const p=new THREE.Vector3(...latest.robot_position).add(new THREE.Vector3(0,0,.55));const delta=p.clone().sub(controls.target).multiplyScalar(.1);controls.target.add(delta);camera.position.add(delta)}controls.update();renderer.render(scene,camera)}
async function startPage(){
  const reset=await action('restart');
  if(!reset.ok){$('#loading').textContent='无法重置导览，请刷新页面重试';return}
  sessionReady=true;
  await loadScene();
}
frame();startPage();
