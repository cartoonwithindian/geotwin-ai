import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { cameraFrameForBounds } from '../src/viewer/camera.js';

function ndcFor(corner, frame, aspect = 1.6, fovDeg = 42) {
  const camera = new THREE.PerspectiveCamera(fovDeg, aspect, 0.1, 10000);
  camera.position.copy(frame.position);
  camera.lookAt(frame.target);
  camera.updateMatrixWorld();
  camera.updateProjectionMatrix();
  return corner.clone().project(camera);
}

describe('camera framing', () => {
  it('fits every corner of a wide campus box into the frustum', () => {
    const bounds = new THREE.Box3(
      new THREE.Vector3(-165, -2.5, -150),
      new THREE.Vector3(165, 27, 150),
    );
    const frame = cameraFrameForBounds(bounds, { aspect: 1.3, padding: 1.08 });
    expect(frame.distance).toBeGreaterThan(10);
    const center = bounds.getCenter(new THREE.Vector3());
    expect(frame.target.distanceTo(center)).toBeLessThan(0.001);
    for (let ix = 0; ix < 2; ix += 1) {
      for (let iy = 0; iy < 2; iy += 1) {
        for (let iz = 0; iz < 2; iz += 1) {
          const corner = new THREE.Vector3(
            ix ? bounds.max.x : bounds.min.x,
            iy ? bounds.max.y : bounds.min.y,
            iz ? bounds.max.z : bounds.min.z,
          );
          const ndc = ndcFor(corner, frame, 1.3);
          expect(Math.abs(ndc.x)).toBeLessThanOrEqual(1);
          expect(Math.abs(ndc.y)).toBeLessThanOrEqual(1);
          expect(ndc.z).toBeGreaterThan(-1);
          expect(ndc.z).toBeLessThan(1);
        }
      }
    }
  });

  it('frames a tall narrow building without using a huge bounding sphere', () => {
    const bounds = new THREE.Box3(
      new THREE.Vector3(-12, 0, -18),
      new THREE.Vector3(12, 80, 18),
    );
    const frame = cameraFrameForBounds(bounds, { aspect: 0.8, padding: 1.15 });
    const radius = bounds.getSize(new THREE.Vector3()).length() / 2;
    expect(frame.distance).toBeLessThan(radius * 6);
    expect(frame.distance).toBeGreaterThan(radius);
  });

  it('returns a stable fallback for an empty box', () => {
    const frame = cameraFrameForBounds(new THREE.Box3());
    expect(frame.position.toArray().every(Number.isFinite)).toBe(true);
    expect(frame.target.toArray()).toEqual([0, 0, 0]);
  });
});
