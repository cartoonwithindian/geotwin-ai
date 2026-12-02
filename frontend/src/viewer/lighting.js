import * as THREE from 'three';

const DAY = {
  hemiSky: 0xd9ecff,
  hemiGround: 0x5e6158,
  hemiIntensity: 1.25,
  sunColor: 0xfff1d6,
  sunIntensity: 2.35,
  fillColor: 0x9ec7e8,
  fillIntensity: 0.55,
  ambient: 0.12,
};

const NIGHT = {
  hemiSky: 0x607fa6,
  hemiGround: 0x182126,
  hemiIntensity: 1.05,
  sunColor: 0xd2e2ff,
  sunIntensity: 1.55,
  fillColor: 0x5d8db4,
  fillIntensity: 0.6,
  ambient: 0.2,
};

export class LightingRig {
  constructor(scene, { mode = 'day' } = {}) {
    this.scene = scene;
    this.mode = mode;

    this.hemisphere = new THREE.HemisphereLight(0xffffff, 0x333333, 1);
    this.hemisphere.name = 'HemisphereLight';
    scene.add(this.hemisphere);

    this.sun = new THREE.DirectionalLight(0xffffff, 2);
    this.sun.name = 'SunLight';
    this.sun.position.set(-160, 260, 120);
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(2048, 2048);
    this.sun.shadow.camera.near = 10;
    this.sun.shadow.camera.far = 1600;
    this.sun.shadow.camera.left = -500;
    this.sun.shadow.camera.right = 500;
    this.sun.shadow.camera.top = 500;
    this.sun.shadow.camera.bottom = -500;
    this.sun.shadow.bias = -0.0005;
    this.sun.shadow.normalBias = 0.04;
    this.sun.target.position.set(0, 0, 0);
    scene.add(this.sun);
    scene.add(this.sun.target);

    this.fill = new THREE.DirectionalLight(0xffffff, 0.5);
    this.fill.name = 'FillLight';
    this.fill.position.set(160, 90, -180);
    scene.add(this.fill);

    this.ambient = new THREE.AmbientLight(0xffffff, 0.1);
    this.ambient.name = 'AmbientLight';
    scene.add(this.ambient);

    this.setMode(mode);
  }

  setMode(mode) {
    this.mode = mode === 'day' ? 'day' : 'night';
    const preset = this.mode === 'day' ? DAY : NIGHT;
    this.hemisphere.color.setHex(preset.hemiSky);
    this.hemisphere.groundColor.setHex(preset.hemiGround);
    this.hemisphere.intensity = preset.hemiIntensity;
    this.sun.color.setHex(preset.sunColor);
    this.sun.intensity = preset.sunIntensity;
    this.fill.color.setHex(preset.fillColor);
    this.fill.intensity = preset.fillIntensity;
    this.ambient.intensity = preset.ambient;
    return this;
  }

  fitToBounds(bounds) {
    if (!bounds || bounds.isEmpty()) {
      this.sun.position.set(-160, 260, 120);
      this.sun.target.position.set(0, 0, 0);
      return;
    }
    const center = bounds.getCenter(new THREE.Vector3());
    const size = bounds.getSize(new THREE.Vector3());
    const extent = Math.max(size.x, size.z, 120);
    this.sun.target.position.set(center.x, 0, center.z);
    this.sun.position.set(center.x - extent * 0.65, extent * 1.1 + 100, center.z + extent * 0.45);
    const shadowSize = Math.max(140, extent * 0.72);
    this.sun.shadow.camera.left = -shadowSize;
    this.sun.shadow.camera.right = shadowSize;
    this.sun.shadow.camera.top = shadowSize;
    this.sun.shadow.camera.bottom = -shadowSize;
    this.sun.shadow.camera.far = extent * 3 + 300;
    this.sun.shadow.camera.updateProjectionMatrix();
    this.fill.position.set(center.x + extent * 0.8, extent * 0.5, center.z - extent * 0.7);
    this.sun.target.updateMatrixWorld();
  }

  dispose() {
    this.scene.remove(this.hemisphere, this.sun, this.sun.target, this.fill, this.ambient);
    this.sun.shadow?.dispose?.();
    this.sun.dispose?.();
    this.fill.dispose?.();
    this.ambient.dispose?.();
    this.hemisphere.dispose?.();
  }
}
