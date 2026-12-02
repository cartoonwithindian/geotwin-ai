import * as THREE from 'three';

export function createCamera(container, { far = 50000 } = {}) {
  const aspect = (container.clientWidth || 1) / (container.clientHeight || 1);
  const camera = new THREE.PerspectiveCamera(42, Math.max(0.1, aspect), 0.1, far);
  camera.position.set(180, 130, 180);
  camera.lookAt(0, 0, 0);
  return camera;
}

export function updateCameraAspect(camera, container) {
  const width = Math.max(1, container.clientWidth);
  const height = Math.max(1, container.clientHeight);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
}

const DEFAULT_DIRECTION = new THREE.Vector3(1, 0.82, 1).normalize();

/**
 * Fit with the real perspective frustum and all eight box corners. A bounding
 * sphere fit (the previous behaviour) was far too loose for wide, low campuses.
 */
export function cameraFrameForBounds(bounds, {
  padding = 1.12,
  direction = DEFAULT_DIRECTION,
  aspect = 1.6,
  fovDeg = 42,
} = {}) {
  if (!bounds || bounds.isEmpty()) {
    return {
      position: new THREE.Vector3(180, 130, 180),
      target: new THREE.Vector3(0, 0, 0),
      distance: 280,
    };
  }
  const center = bounds.getCenter(new THREE.Vector3());
  const size = bounds.getSize(new THREE.Vector3());
  const dir = direction.clone().normalize();
  const forward = dir.clone().multiplyScalar(-1);
  const worldUp = new THREE.Vector3(0, 1, 0);
  const right = new THREE.Vector3().crossVectors(forward, worldUp);
  if (right.lengthSq() < 1e-8) right.set(1, 0, 0);
  right.normalize();
  const up = new THREE.Vector3().crossVectors(right, forward).normalize();
  const verticalFov = THREE.MathUtils.degToRad(fovDeg);
  const horizontalFov = 2 * Math.atan(Math.tan(verticalFov / 2) * Math.max(0.25, aspect));
  const tanVertical = Math.tan(verticalFov / 2);
  const tanHorizontal = Math.tan(horizontalFov / 2);
  let distance = 0;
  const corner = new THREE.Vector3();
  for (let ix = 0; ix < 2; ix += 1) {
    for (let iy = 0; iy < 2; iy += 1) {
      for (let iz = 0; iz < 2; iz += 1) {
        corner.set(
          ix ? bounds.max.x : bounds.min.x,
          iy ? bounds.max.y : bounds.min.y,
          iz ? bounds.max.z : bounds.min.z,
        ).sub(center);
        const along = corner.dot(dir);
        distance = Math.max(
          distance,
          along + Math.abs(corner.dot(right)) * padding / tanHorizontal,
          along + Math.abs(corner.dot(up)) * padding / tanVertical,
        );
      }
    }
  }
  distance = Math.max(distance, Math.max(size.x, size.y, size.z) * 0.65);
  const position = center.clone().addScaledVector(dir, distance);
  return { position, target: center, distance };
}

export function fitCameraToBounds(camera, controls, bounds, options = {}) {
  const frame = cameraFrameForBounds(bounds, {
    ...options,
    aspect: options.aspect ?? camera.aspect ?? 1.6,
    fovDeg: options.fovDeg ?? camera.fov ?? 42,
  });
  camera.position.copy(frame.position);
  camera.near = Math.max(0.1, frame.distance / 2000);
  camera.far = Math.max(2000, frame.distance * 40);
  camera.updateProjectionMatrix();
  controls.target.copy(frame.target);
  controls.minDistance = Math.max(2, frame.distance / 80);
  controls.maxDistance = Math.max(500, frame.distance * 8);
  controls.update();
  return frame;
}

export function cameraPositionForBuilding(center, radius = 20) {
  const offset = Math.max(radius * 2.6, 30);
  return {
    target: center.clone().setY(center.y + Math.min(radius * 0.35, 12)),
    position: center
      .clone()
      .add(new THREE.Vector3(offset, offset * 0.82, offset))
      .setY(center.y + Math.max(radius * 1.2, 22)),
  };
}
