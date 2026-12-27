// The printer and the filament box as a simplified 3D model. Travel, bed and the
// places of sensors are as in Anycubic's printer.cfg, the rest is by eye.
//
// Everything is in mm inside of `root`: x to the right, y up, z to the front.
// The nozzle stays at z = 0: on this printer the bed moves.
import * as THREE from "three";

const BED = 420;            // printable, square
const FLOOR = -120;         // below the bed's surface
const ACE = { x: 760, y: FLOOR, z: 60, w: 365, h: 230, d: 280 };
const SCREEN = { w: 62, h: 110 };

const plastic = (color, more) => new THREE.MeshStandardMaterial(
  { color, roughness: 0.7, metalness: 0.1, ...more });
const dark = plastic(0x454c57), black = plastic(0x1c1f24), metal = plastic(0x9aa3ad,
  { roughness: 0.35, metalness: 0.8 }), light = plastic(0xd5d9de);

function box(parent, material, w, h, d, x, y, z) {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
  mesh.position.set(x, y, z);
  parent.add(mesh);
  return mesh;
}

function cylinder(parent, material, radius, length, x, y, z, axis = "y", radius2 = radius) {
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius2, length, 32), material);
  if (axis === "x") mesh.rotation.z = Math.PI / 2;
  if (axis === "z") mesh.rotation.x = Math.PI / 2;
  mesh.position.set(x, y, z);
  parent.add(mesh);
  return mesh;
}

function fan(parent, radius, x, y, z) {
  const group = new THREE.Group();
  for (let i = 0; i < 5; i++) {
    const blade = box(group, light, radius * 0.9, 3, radius * 0.35, 0, 0, 0);
    blade.rotation.y = i * Math.PI * 2 / 5;
    blade.translateX(radius * 0.5);
  }
  group.rotation.x = Math.PI / 2;
  group.position.set(x, y, z);
  parent.add(group);
  return group;
}

// A line whose first part shows filament: a tube that is filled up to somewhere
class Tube {
  constructor(parent) {
    this.points = 40;
    this.position = new THREE.BufferAttribute(new Float32Array(this.points * 3), 3);
    const line = (color, opacity) => {
      const geometry = new THREE.BufferGeometry().setAttribute("position", this.position);
      const result = new THREE.Line(geometry, new THREE.LineBasicMaterial(
        { color, transparent: opacity < 1, opacity }));
      result.frustumCulled = false;
      parent.add(result);
      return result;
    };
    this.empty = line(0xffffff, 0.25);
    this.filament = line(0xffffff, 1);
  }

  update(from, to, color, filled) {
    const curve = new THREE.CubicBezierCurve3(from, new THREE.Vector3(from.x, from.y + 420, from.z),
      new THREE.Vector3(to.x + 60, to.y + 330, to.z), to);
    curve.getPoints(this.points - 1).forEach((p, i) => this.position.setXYZ(i, p.x, p.y, p.z));
    this.position.needsUpdate = true;
    this.filament.material.color.setRGB(...color, THREE.SRGBColorSpace);
    this.filament.geometry.setDrawRange(0, Math.ceil(filled * this.points));
  }
}

// What was printed, as lines on the bed
class Path {
  constructor(parent) {
    this.group = new THREE.Group();
    parent.add(this.group);
    this.material = new THREE.LineBasicMaterial({ vertexColors: true });
    this.clear();
  }

  clear() {
    this.lines?.geometry.dispose();
    this.lines = null;    // grow() would copy its many vertices into a small one
    this.group.clear();
    this.count = 0;       // vertices
    this.last = null;
    this.room = 0;
    this.known = 0;       // points of the printer
    this.grow(1 << 14);
  }

  grow(room) {
    const old = this.lines;
    const position = new Float32Array(room * 3), color = new Float32Array(room * 3);
    if (old) {
      position.set(old.geometry.attributes.position.array);
      color.set(old.geometry.attributes.color.array);
      old.geometry.dispose();
      this.group.remove(old);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(position, 3));
    geometry.setAttribute("color", new THREE.BufferAttribute(color, 3));
    this.lines = new THREE.LineSegments(geometry, this.material);
    this.lines.frustumCulled = false;
    this.group.add(this.lines);
    this.room = room;
  }

  add(message) {
    const start = new DataView(message).getUint32(0, true);
    const points = new Float32Array(message.slice(4));
    if (start < this.known - 1) this.clear();
    const tone = new THREE.Color(), before = this.count;
    // The last point is sent again, because it may have moved
    const vertex = p => [p[0], p[2], -p[1]];
    for (let i = 0; i < points.length; i += 4) {
      const point = points.subarray(i, i + 4);
      if (point[3] > 0 && this.last && start + i / 4 >= this.known) {
        if (this.count + 2 > this.room) this.grow(this.room * 2);
        const { position, color: colors } = this.lines.geometry.attributes;
        position.array.set([...vertex(this.last), ...vertex(point)], this.count * 3);
        // Black would not be seen, and neighbouring layers differ a little
        tone.setRGB(...[16, 8, 0].map(bit => Math.max(28, point[3] - 1 >> bit & 255) / 255),
          THREE.SRGBColorSpace);
        const shade = 0.72 + 0.28 * (Math.round(point[2] / 0.2) % 2);
        for (let v = 0; v < 2; v++) {
          colors.array.set([tone.r * shade, tone.g * shade, tone.b * shade],
            (this.count + v) * 3);
        }
        this.count += 2;
      }
      this.last = Float32Array.from(point);
    }
    this.known = start + points.length / 4;
    if (this.count === before) return;
    for (const name of ["position", "color"]) {
      const attribute = this.lines.geometry.attributes[name];
      attribute.addUpdateRange(before * 3, (this.count - before) * 3);
      attribute.needsUpdate = true;
    }
    this.lines.geometry.setDrawRange(0, this.count);
  }
}

export class Model {
  constructor(screenCanvas) {
    this.root = new THREE.Group();
    this.frame();
    this.moving();
    this.touchscreen(screenCanvas);
    this.boxes = [this.filamentBox(ACE.x), this.filamentBox(ACE.x + ACE.w + 40)];
    this.network();
  }

  frame() {
    const { root } = this;
    for (const x of [90, 330]) box(root, dark, 60, 50, 640, x, FLOOR + 45, 0);
    box(root, dark, 640, 60, 90, 210, FLOOR + 50, 0);
    for (const x of [-95, 515]) {
      box(root, dark, 40, 690, 45, x, FLOOR + 395, -45);
      cylinder(root, metal, 4, 600, x + (x < 0 ? 28 : -28), FLOOR + 390, -45);
    }
    box(root, dark, 650, 40, 45, 210, FLOOR + 760, -45);
    for (const x of [-70, 490]) {
      for (const z of [-30, 30]) cylinder(root, black, 18, 20, x, FLOOR + 10, z);
    }
    // USB stick, in the front of the base next to the screen
    this.stick = new THREE.Group();
    this.stick.position.set(405, FLOOR + 50, 45);
    root.add(this.stick);
    box(this.stick, metal, 12, 5, 12, 0, 0, 6);
    box(this.stick, plastic(0xe0483a), 18, 9, 38, 0, 0, 31);
  }

  moving() {
    const bed = this.bed = new THREE.Group();
    this.root.add(bed);
    box(bed, metal, BED + 30, 6, BED + 30, BED / 2, -7, -BED / 2);
    this.plate = box(bed, plastic(0xb08a3c, { roughness: 0.9 }),
      BED + 10, 3, BED + 10, BED / 2, -1.6, -BED / 2);
    const grid = new THREE.GridHelper(BED, 14, 0x5c4a22, 0x7d642f);
    grid.position.set(BED / 2, 0.1, -BED / 2);
    bed.add(grid);
    this.path = new Path(bed);

    const beam = this.beam = new THREE.Group();
    this.root.add(beam);
    box(beam, dark, 590, 36, 30, 210, 62, -45);
    box(beam, metal, 560, 6, 6, 210, 62, -27);
    for (const x of [-95, 515]) box(beam, black, 62, 90, 60, x, 62, -45);

    const head = this.head = new THREE.Group();
    beam.add(head);
    box(head, light, 78, 92, 58, 0, 68, 8);
    box(head, black, 58, 40, 2, 0, 76, 38);
    this.partFan = fan(head, 17, -14, 76, 41);
    this.nozzleFan = fan(head, 12, 18, 76, 41);
    this.block = box(head, plastic(0x8f7a5a, { metalness: 0.6 }), 22, 14, 22, 0, 14, 0);
    this.tip = cylinder(head, plastic(0xc9a24b, { metalness: 0.7 }), 5, 8, 0, 4, 0, "y", 0.6);
    this.hub = new THREE.Vector3(0, 116, 8);
    cylinder(head, black, 14, 16, 0, 118, 8);
  }

  touchscreen(canvas) {
    const holder = new THREE.Group();
    holder.position.set(470, FLOOR + 92, 78);
    holder.rotation.x = -0.45;
    this.root.add(holder);
    box(holder, black, SCREEN.w + 16, SCREEN.h + 22, 14, 0, 0, -8);
    this.screenCanvas = canvas;
    this.newScreenTexture();
    this.screen = new THREE.Mesh(new THREE.PlaneGeometry(SCREEN.w, SCREEN.h),
      new THREE.MeshBasicMaterial({ map: this.screenTexture, toneMapped: false }));
    // The panel is mounted on its side: turn the picture a quarter to the right
    const uv = this.screen.geometry.attributes.uv;
    for (let i = 0; i < uv.count; i++) {
      const [u, v] = [uv.getX(i), uv.getY(i)];
      uv.setXY(i, 1 - v, u);
    }
    holder.add(this.screen);
    this.screenHolder = holder;
  }

  newScreenTexture() {
    this.screenTexture?.dispose();
    this.screenTexture = new THREE.CanvasTexture(this.screenCanvas);
    this.screenTexture.colorSpace = THREE.SRGBColorSpace;
    this.screenTexture.generateMipmaps = false;
    this.screenTexture.minFilter = THREE.LinearFilter;
    if (this.screen) this.screen.material.map = this.screenTexture;
  }

  filamentBox(x) {
    const group = new THREE.Group(), tubes = new THREE.Group();
    group.position.set(x, ACE.y, ACE.z);
    this.root.add(group, tubes);
    box(group, light, ACE.w, 90, ACE.d, 0, 45, 0);
    box(group, dark, ACE.w - 40, 44, 2, 0, 46, ACE.d / 2 + 1);
    const lamp = box(group, new THREE.MeshBasicMaterial({ color: 0x333333 }),
      26, 5, 3, ACE.w / 2 - 40, 78, ACE.d / 2 + 1);
    const lid = box(group, new THREE.MeshStandardMaterial(
      { color: 0xbfd4e6, transparent: true, opacity: 0.16, roughness: 0.1, depthWrite: false }),
      ACE.w, 140, ACE.d, 0, 160, 0);
    lid.renderOrder = 1;
    const spools = [0, 1, 2, 3].map(i => {
      const spool = new THREE.Group();
      spool.position.set((i - 1.5) * 86, 150, 0);
      group.add(spool);
      for (const side of [-33, 33]) {
        cylinder(spool, plastic(0x3a4049, { transparent: true, opacity: 0.55 }),
          98, 3, side, 0, 0, "x");
        // A mark, so that one can see it turn
        box(spool, light, 3.4, 22, 9, side, 78, 0);
      }
      const roll = cylinder(spool, plastic(0xffffff), 1, 62, 0, 0, 0, "x");
      return { spool, roll, tube: new Tube(tubes),
        outlet: new THREE.Vector3(x + (i - 1.5) * 30, ACE.y + 90, ACE.z - ACE.d / 2 - 6) };
    });
    return { group, tubes, lamp, spools };
  }

  network() {
    const group = new THREE.Group();
    group.position.set(660, FLOOR, -330);
    this.root.add(group);
    box(group, dark, 170, 34, 100, 0, 17, 0);
    this.lamps = [0, 1, 2, 3].map(i => box(group, new THREE.MeshBasicMaterial({ color: 0x2a2f36 }),
      7, 4, 2, -50 + i * 32, 24, 51));
    this.cable = new THREE.Line(new THREE.BufferGeometry(),
      new THREE.LineBasicMaterial({ color: 0x4f9dff }));
    this.cable.frustumCulled = false;
    this.root.add(this.cable);
    this.plug = box(this.root, light, 14, 10, 20, 0, 0, 0);
    this.showCable(true);
  }

  showCable(on) {
    if (this.cableOn === on) return;
    this.cableOn = on;
    const from = new THREE.Vector3(600, FLOOR + 14, -385);
    const to = on ? new THREE.Vector3(520, FLOOR + 50, -80) : new THREE.Vector3(620, FLOOR + 6, -130);
    this.cable.geometry.setFromPoints(new THREE.CubicBezierCurve3(from,
      new THREE.Vector3(560, FLOOR + 5, -480), new THREE.Vector3(to.x + 30, FLOOR + 5, to.z - 120),
      to).getPoints(30));
    this.plug.position.copy(to);
  }

  // Everything that follows the state of the printer
  update(state, seconds) {
    const { world, printer, ace } = state;
    let animated = false;
    if (world) {
      const [x, y, , z] = world.axis.map(a => a.pos);
      this.bed.position.z = y;
      this.beam.position.y = z;
      this.head.position.x = x;
      glow(this.block.material, (world.nozzle.temp - 40) / 220);
      glow(this.tip.material, (world.nozzle.temp - 40) / 220);
      glow(this.plate.material, (world.bed.temp - 35) / 130);
      this.partFan.rotation.y += world.part_fan * seconds * 25;
      this.nozzleFan.rotation.y += world.nozzle_fan * seconds * 25;
      animated = world.part_fan > 0 || world.nozzle_fan > 0;
      this.lamps[0].material.color.set(printer?.cable && printer?.booted ? 0x52e07a : 0x2a2f36);
      this.lamps[1].material.color.set(0x52e07a); // the server
    }
    this.showCable(printer?.cable ?? true);
    this.stick.visible = !!(printer?.usb || printer?.stick);
    const lit = printer?.power ? (printer.backlight ?? 0) / 255 : 0;
    this.screen.material.color.setScalar(lit ? 0.35 + 0.65 * lit : 0);
    if (ace) {
      const hub = this.root.worldToLocal(this.head.localToWorld(this.hub.clone()));
      this.showBox(this.boxes[0], ace, hub);
      this.showBox(this.boxes[1], ace.second, hub);
      this.boxes[1].group.visible = this.boxes[1].tubes.visible = ace.second.plugged;
    }
    return animated;
  }

  showBox({ lamp, spools }, ace, hub) {
    lamp.material.color.set(!ace.plugged ? 0x333333 : ace.on_bus ? 0x52e07a : 0xffb35c);
    spools.forEach(({ spool, roll, tube, outlet }, i) => {
      const slot = ace.slots[i], color = slot.color.map(c => c / 255);
      roll.visible = !slot.empty;
      const radius = 35 + 58 * Math.sqrt(slot.left);
      roll.scale.set(radius, 1, radius);
      roll.material.color.setRGB(...color, THREE.SRGBColorSpace);
      spool.rotation.x = -slot.tip / radius;
      tube.update(outlet, hub, color, slot.empty ? 0 : Math.min(1, slot.tip / ace.head));
    });
  }

  // Touch: from the place on the panel to the pixels, the same quarter turn
  pixel(uv) {
    return [uv.x * this.screenCanvas.width, (1 - uv.y) * this.screenCanvas.height];
  }
}

function glow(material, amount) {
  amount = Math.max(0, Math.min(1, amount));
  material.emissive.setRGB(0.95 * amount, 0.16 * amount, 0.02 * amount);
}
