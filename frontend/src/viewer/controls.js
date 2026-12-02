import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

export function createControls(camera, domElement) {
  const controls = new OrbitControls(camera, domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.075;
  controls.screenSpacePanning = false;
  controls.rotateSpeed = 0.55;
  controls.zoomSpeed = 0.9;
  controls.panSpeed = 0.7;
  controls.minDistance = 3;
  controls.maxDistance = 9000;
  controls.maxPolarAngle = Math.PI * 0.495;
  controls.minPolarAngle = 0.02;
  controls.target.set(0, 0, 0);
  controls.update();
  return controls;
}

export function setControlMode(controls, mode) {
  if (mode === 'pan') {
    controls.enableRotate = false;
    controls.enablePan = true;
  } else if (mode === 'zoom') {
    controls.enableRotate = true;
    controls.enablePan = true;
  } else {
    controls.enableRotate = true;
    controls.enablePan = true;
  }
}
