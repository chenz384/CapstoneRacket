// web/app_esp32.js
// ESP32 IMU 6轴数据接收与显示
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const $ = (id) => document.getElementById(id);

// =========================================================================
// 1. 动态构建"调试模式"面板
// =========================================================================
const controlsPanel = document.querySelector('.controls');
const bottomBtns = controlsPanel.querySelector('.btns');

const debugSwitchRow = document.createElement('div');
debugSwitchRow.className = 'row';
debugSwitchRow.style.marginTop = '10px';
debugSwitchRow.style.borderTop = '1px solid rgba(255,255,255,0.1)';
debugSwitchRow.style.paddingTop = '10px';
debugSwitchRow.innerHTML = `
  <label style="color:#fbbf24; font-weight:bold;">🛠️ 调试模式</label>
  <div class="toggle">
    <div class="switch" id="toggleDebug" data-on="false" role="switch"></div>
  </div>
`;
controlsPanel.insertBefore(debugSwitchRow, bottomBtns);

const debugContainer = document.createElement('div');
debugContainer.id = 'debugContainer';
debugContainer.style.display = 'none';
debugContainer.style.flexDirection = 'column';
debugContainer.style.gap = '6px';
debugContainer.style.padding = '10px';
debugContainer.style.background = 'rgba(0,0,0,0.3)';
debugContainer.style.borderRadius = '12px';
debugContainer.style.marginTop = '5px';
controlsPanel.insertBefore(debugContainer, bottomBtns);

const toggleDebug = debugSwitchRow.querySelector('#toggleDebug');
toggleDebug.addEventListener('click', () => {
  const isOn = toggleDebug.dataset.on === 'true';
  toggleDebug.dataset.on = !isOn;
  debugContainer.style.display = !isOn ? 'flex' : 'none';
});

function createSliderRow(id, label, color, min, max, initialVal) {
  const row = document.createElement('div');
  row.className = 'row';
  row.style.padding = '2px 0';
  row.style.display = 'flex';
  row.style.alignItems = 'center';
  const inputStyle = `width: 60px; background: rgba(0,0,0,0.4); border: 1px solid rgba(255,255,255,0.2); color: ${color}; border-radius: 4px; padding: 2px; font-family: monospace; font-size: 12px; text-align: center; margin: 0 8px;`;
  row.innerHTML = `<label style="color:${color}; font-size:12px; width:45px; flex:none;">${label}</label><input id="${id}Num" type="number" step="0.01" value="${initialVal}" style="${inputStyle}"><input id="${id}" type="range" min="${min}" max="${max}" step="0.01" value="${initialVal}" style="flex:1;">`;
  debugContainer.appendChild(row);
  setTimeout(() => {
    const rangeEl = $(id); const numEl = $(id + 'Num');
    const update = () => { window.updateModelTransform(); };
    rangeEl.addEventListener('input', () => { numEl.value = rangeEl.value; update(); });
    numEl.addEventListener('input', () => { rangeEl.value = numEl.value; update(); });
  }, 0);
}

// 设定精确初始值
createSliderRow('fixRotX', '旋转 X', '#ff7777', -3.2, 3.2, 0.49);
createSliderRow('fixRotY', '旋转 Y', '#77ff77', -3.2, 3.2, -0.02);
createSliderRow('fixRotZ', '旋转 Z', '#7777ff', -3.2, 3.2, -0.72);
const hr = document.createElement('div'); hr.style.height = '1px'; hr.style.background = 'rgba(255,255,255,0.05)'; hr.style.margin = '5px 0'; debugContainer.appendChild(hr);
createSliderRow('fixPosX', '位移 X', '#ffcc77', -5.0, 5.0, -0.52);
createSliderRow('fixPosY', '手臂长', '#ccff77',  0.0, 8.0, 3.0);
createSliderRow('fixPosZ', '位移 Z', '#77ccff', -5.0, 5.0, -0.41);

// =========================================================================
// 2. 场景与地面
// =========================================================================
const scene = new THREE.Scene();
const skyColor = 0x87ceeb;
scene.background = new THREE.Color(skyColor);
scene.fog = new THREE.Fog(skyColor, 5, 45);

const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.05, 200);
const initialCamPos = { x: 0.9, y: 1.2, z: 7.0 };
camera.position.set(initialCamPos.x, initialCamPos.y, initialCamPos.z);

const renderer = new THREE.WebGLRenderer({ canvas: $('stage'), antialias: true, alpha: true, powerPreference: 'high-performance' });
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.shadowMap.enabled = true;

const texLoader = new THREE.TextureLoader();
const grassTexture = texLoader.load('https://threejs.org/examples/textures/terrain/grasslight-big.jpg');
grassTexture.wrapS = grassTexture.wrapT = THREE.RepeatWrapping;
grassTexture.repeat.set(20, 20);
const ground = new THREE.Mesh(new THREE.PlaneGeometry(100, 100), new THREE.MeshStandardMaterial({ map: grassTexture, color: 0x44aa44, roughness: 0.8 }));
ground.rotation.x = -Math.PI / 2; ground.position.y = -0.9; ground.receiveShadow = true;
scene.add(ground);

const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;

scene.add(new THREE.AmbientLight(0xffffff, 0.4));
const keyLight = new THREE.DirectionalLight(0xffffff, 2.5);
keyLight.position.set(5, 10, 7); keyLight.castShadow = true;
scene.add(keyLight);
const worldAxes = new THREE.AxesHelper(5); scene.add(worldAxes);

// =========================================================================
// 3. 模型与核心逻辑
// =========================================================================
const racketPivot = new THREE.Group();
scene.add(racketPivot);
const scaleGroup = new THREE.Group();
racketPivot.add(scaleGroup);

let rawModel = null, modelLoaded = false;
window.updateModelTransform = function() {
  if(!rawModel) return;
  rawModel.rotation.set(Number($('fixRotXNum').value), Number($('fixRotYNum').value), Number($('fixRotZNum').value));
  scaleGroup.position.set(Number($('fixPosXNum').value), Number($('fixPosYNum').value), Number($('fixPosZNum').value));
};

new GLTFLoader().load('./models/racket.glb', (gltf) => {
  rawModel = gltf.scene;
  rawModel.traverse(obj => { if (obj.isMesh) obj.castShadow = true; });
  scaleGroup.add(rawModel);
  const box = new THREE.Box3().setFromObject(rawModel);
  rawModel.position.sub(box.getCenter(new THREE.Vector3()));
  scaleGroup.scale.setScalar(1.6 / Math.max(...box.getSize(new THREE.Vector3()).toArray()));
  window.updateModelTransform();
  modelLoaded = true; $('modelState').textContent = 'model: ready';
});

// =========================================================================
// 4. WebSocket 与 渲染 - 接收ESP32 IMU数据
// =========================================================================
let liveBuffer = [];
let lastMsgT = 0;

// 连接到本地Python服务器 (esp32_racket_server.py)
const ws = new WebSocket('ws://localhost:8765');

ws.onopen = () => {
  $('wsDot').style.background = '#22c55e';
  $('status').textContent = 'Server connected';
};

ws.onmessage = (evt) => {
  const msg = JSON.parse(evt.data);

  if (msg.type === 'quat') {
    // 接收融合后的四元数 (与原v5版本兼容)
    const q = new THREE.Quaternion(msg.x, msg.y, msg.z, msg.w).normalize();
    const t = performance.now();
    lastMsgT = t;
    liveBuffer.push({ t, q });
    while (liveBuffer.length && liveBuffer[0].t < t - 6000) liveBuffer.shift();
    $('bufLen').textContent = liveBuffer.length;
    $('quat').textContent = `w:${msg.w.toFixed(2)} x:${msg.x.toFixed(2)} y:${msg.y.toFixed(2)} z:${msg.z.toFixed(2)}`;
  }
  else if (msg.type === 'imu') {
    // 显示原始IMU数据 (调试用)
    const t = performance.now();
    lastMsgT = t;
    $('imuRaw').textContent = `AX:${msg.ax.toFixed(2)} AY:${msg.ay.toFixed(2)} AZ:${msg.az.toFixed(2)} | GX:${msg.gx.toFixed(1)} GY:${msg.gy.toFixed(1)} GZ:${msg.gz.toFixed(1)}`;
  }
  else if (msg.type === 'esp32_status') {
    // ESP32连接状态
    console.log('ESP32 Status:', msg.msg);
  }
};

ws.onerror = (err) => {
  console.error('WebSocket error:', err);
  $('wsDot').style.background = '#ef4444';
  $('status').textContent = 'WS Error';
};

ws.onclose = () => {
  $('wsDot').style.background = '#f59e0b';
  $('status').textContent = 'WS Disconnected';
};

let playing = false, playSeq = null, playIdx = 0;
const DATA_FPS = 60;
const PLAYBACK_SPEED = 0.5;
let targetQuat = new THREE.Quaternion(0,0,0,1);
let lastFrameT = performance.now();

function animate() {
  requestAnimationFrame(animate);
  const t = performance.now(); const dt = t - lastFrameT; lastFrameT = t;
  if (lastMsgT > 0) $('age').textContent = ((t - lastMsgT) / 1000).toFixed(2) + 's';

  if (playing && playSeq) {
    playIdx += (DATA_FPS / 1000) * dt * PLAYBACK_SPEED;
    if (playIdx >= playSeq.length) { playing = false; playIdx = 0; $('playMode').textContent = 'PAUSED'; }
    else { targetQuat.copy(playSeq[Math.floor(playIdx)]); }
  }

  const alpha = Number($('smooth').value);
  if (alpha <= 0) racketPivot.quaternion.copy(targetQuat);
  else racketPivot.quaternion.slerp(targetQuat, alpha);

  controls.update(); renderer.render(scene, camera);
  if (t % 500 < 20) $('fps').textContent = (1000 / dt).toFixed(0);
}

// --- 事件绑定 ---
$('btnPlayOnce').addEventListener('click', () => {
  if (liveBuffer.length < 2 || playing) return;
  playSeq = liveBuffer.map(it => it.q.clone());
  playIdx = 0; playing = true; $('playMode').textContent = `PLAYING (${PLAYBACK_SPEED}x)`;
});

// 重置视角 + 重置球拍状态
$('btnReset').addEventListener('click', () => {
    // 1. 摄像头复位
    controls.reset();
    camera.position.set(initialCamPos.x, initialCamPos.y, initialCamPos.z);

    // 2. 球拍姿态复位 (归零)
    targetQuat.set(0, 0, 0, 1);
    racketPivot.quaternion.set(0, 0, 0, 1);

    // 3. 清空缓冲区
    liveBuffer = [];
    playSeq = null;
    playing = false;

    // 4. UI 状态重置
    $('bufLen').textContent = '0';
    $('playMode').textContent = 'PAUSED (RESET)';
});

$('smooth').addEventListener('input', () => $('smoothVal').textContent = Number($('smooth').value).toFixed(2));
$('toggleGrid').addEventListener('click', function() { const now = this.dataset.on !== 'true'; this.dataset.on = now; ground.visible = now; });
$('toggleAxes').addEventListener('click', function() { const now = this.dataset.on !== 'true'; this.dataset.on = now; worldAxes.visible = now; });

window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// 添加IMU原始数据显示到顶部栏
const imuDisplay = document.createElement('div');
imuDisplay.className = 'kv';
imuDisplay.innerHTML = '<span class="k">IMU</span><span class="mono" id="imuRaw">-</span>';
document.querySelector('.brand .sub').appendChild(imuDisplay);

animate();
