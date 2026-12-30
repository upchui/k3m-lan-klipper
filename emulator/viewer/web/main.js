import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { Model } from "./model.js";
import { Screen } from "./screen.js";

const TEXTS = {
  en: {
    heaters: "Heaters", motion: "Motion", box: "Filament box", look: "View", do: "Hardware",
    view_printer: "Printer", view_nozzle: "Nozzle", view_screen: "Screen", view_box: "Box",
    bed: "Bed", nozzle: "Nozzle", heating: "on", off_for: s => `off for ${s} s`, never: "never on",
    position: "Position", stop: "Endstop", probe: "Probe", touched: "touches the bed",
    knife: "Knife", pressed: "cuts", cuts: n => `has cut ${n} times`,
    motors: "Motors", motors_on: "on", motors_off: "off", lag: "MCU delay",
    stick: "USB stick", stick_in: "Plug in", stick_out: "Pull out", add_files: "Add files …",
    no_files: "empty. Files can also be dropped anywhere on this page",
    remove: name => `Delete ${name}`, copying: (name, part) => `Copying ${name} … ${part} %`,
    speed: "Speed", slow: s => `slow motion, ${s} %`,
    unplug: "Pull the network cable", plug: "Plug in the network cable",
    power_cycle: "Power cycle", usb_out: "Unplug the box", usb_in: "Plug in the box",
    usb2_out: "Unplug the second box", usb2_in: "Plug in a second box",
    to_generation: name => `Change to ${name}`,
    confirm: "Switch the printer off and on again? A running print is lost.",
    waiting: "Waiting for the printer …", off: "Off", starting: "The printer is starting …",
    installing: n => `Installs ${n} from a USB stick …`, running: "Running",
    unplugged: "Running, network cable is pulled", empty: "empty", drying: t => `Drying, ${t} °C`,
    lost: "No connection to the emulator", box_off: "not connected",
    control: "Who controls it", by_printer: "GoKlipper in the printer",
    by_server: "Klipper on the server, through the tunnel", by_unknown: "Printer does not answer",
    by_busy: "Printer is busy, Rinkhals answers later",
    load: "load", unload: "pull out", new_spool: "new spool",
    clear_bed: "Clear the bed",
    resetting: "Resetting …", reset: "Reset the printer",
    confirm_reset: "Reset the printer? It forgets everything it has stored, the bed is " +
      "cleared, and all spools are new. Then it installs Rinkhals again, which takes some " +
      "minutes. Klipper on the server keeps its files.",
    take: "Klipper takes over", give: "Back to GoKlipper", switching: "Switching …",
  },
  de: {
    heaters: "Heizungen", motion: "Bewegung", box: "Filamentbox", look: "Ansicht", do: "Hardware",
    view_printer: "Drucker", view_nozzle: "Düse", view_screen: "Bildschirm", view_box: "Box",
    bed: "Bett", nozzle: "Düse", heating: "an", off_for: s => `seit ${s} s aus`, never: "noch nie an",
    position: "Position", stop: "Endschalter", probe: "Taster", touched: "berührt das Bett",
    knife: "Messer", pressed: "schneidet", cuts: n => `hat ${n}-mal geschnitten`,
    motors: "Motoren", motors_on: "an", motors_off: "aus", lag: "Verzug der Platinen",
    stick: "USB-Stick", stick_in: "Einstecken", stick_out: "Abziehen",
    add_files: "Dateien hinzufügen …",
    no_files: "leer. Dateien kann man auch irgendwo auf diese Seite ziehen",
    remove: name => `${name} löschen`, copying: (name, part) => `Kopiere ${name} … ${part} %`,
    speed: "Tempo", slow: s => `Zeitlupe, ${s} %`,
    unplug: "Netzwerkkabel ziehen", plug: "Netzwerkkabel einstecken",
    power_cycle: "Aus- und einschalten", usb_out: "Box abziehen", usb_in: "Box einstecken",
    usb2_out: "Zweite Box abziehen", usb2_in: "Zweite Box einstecken",
    to_generation: name => `Gegen ${name} tauschen`,
    confirm: "Drucker aus- und wieder einschalten? Ein laufender Druck geht verloren.",
    waiting: "Warte auf den Drucker …", off: "Aus", starting: "Der Drucker startet …",
    installing: n => `Installiert ${n} vom USB-Stick …`, running: "Läuft",
    unplugged: "Läuft, Netzwerkkabel gezogen", empty: "leer", drying: t => `Trocknet, ${t} °C`,
    lost: "Keine Verbindung zum Emulator", box_off: "nicht verbunden",
    control: "Wer steuert", by_printer: "GoKlipper im Drucker",
    by_server: "Klipper auf dem Server, durch den Tunnel", by_unknown: "Drucker antwortet nicht",
    by_busy: "Drucker ist beschäftigt, Rinkhals antwortet später",
    load: "laden", unload: "ausziehen", new_spool: "neue Spule",
    clear_bed: "Bett leeren",
    resetting: "Setze zurück …", reset: "Drucker zurücksetzen",
    confirm_reset: "Drucker zurücksetzen? Er vergisst alles, was er gespeichert hat, das Bett " +
      "wird geleert, und alle Spulen sind neu. Danach installiert er Rinkhals noch einmal, das " +
      "dauert einige Minuten. Klipper auf dem Server behält seine Dateien.",
    take: "Klipper übernimmt", give: "Zurück zu GoKlipper", switching: "Schalte um …",
  },
};
const german = navigator.language.startsWith("de");
const T = TEXTS[german ? "de" : "en"];
document.documentElement.lang = german ? "de" : "en";
for (const e of document.querySelectorAll("[data-text]")) e.textContent = T[e.dataset.text];
const $ = id => document.getElementById(id);
const number = (value, digits) => value.toLocaleString(german ? "de" : "en",
  { minimumFractionDigits: digits, maximumFractionDigits: digits });

// Scene

const renderer = new THREE.WebGLRenderer({ canvas: $("view"), antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x1d2128);
const camera = new THREE.PerspectiveCamera(40, 1, 5, 8000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.maxPolarAngle = Math.PI * 0.52;
scene.add(new THREE.HemisphereLight(0xffffff, 0x5a6472, 2.2));
const sun = new THREE.DirectionalLight(0xffffff, 2);
sun.position.set(600, 1200, 900);
scene.add(sun);
const floor = new THREE.GridHelper(3000, 30, 0x2c333c, 0x232930);
floor.position.set(300, -121, 0);
scene.add(floor);

let dirty = true;
const touched = () => { dirty = true; };
const socketUrl = path => `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;
const screen = new Screen(socketUrl("/screen"), resized => {
  if (resized) model.newScreenTexture();
  model.screenTexture.needsUpdate = true;
  touched();
});
const model = new Model(screen.canvas);
scene.add(model.root);

const VIEWS = {
  printer: () => [new THREE.Vector3(300, 190, 0), new THREE.Vector3(400, 640, 1800)],
  nozzle: () => {
    const p = model.tip.getWorldPosition(new THREE.Vector3());
    return [p, p.clone().add(new THREE.Vector3(60, 90, 240))];
  },
  screen: () => {
    const p = model.screen.getWorldPosition(new THREE.Vector3());
    const out = new THREE.Vector3(0, 0, 215).applyQuaternion(
      model.screen.getWorldQuaternion(new THREE.Quaternion()));
    return [p, p.clone().add(out)];
  },
  box: () => [new THREE.Vector3(760, 10, 40), new THREE.Vector3(850, 420, 800)],
};

function look(name) {
  const [target, position] = VIEWS[name]();
  controls.target.copy(target);
  camera.position.copy(position);
  controls.update();
  touched();
}
for (const b of document.querySelectorAll("[data-view]")) b.onclick = () => look(b.dataset.view);
controls.addEventListener("change", touched);

function resize() {
  renderer.setSize(innerWidth, innerHeight, false);
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  touched();
}
addEventListener("resize", resize);

// Touching the printer's screen

const ray = new THREE.Raycaster();
let touching = null; // the pixel under the finger
function screenPixel(event) {
  ray.setFromCamera(new THREE.Vector2(event.clientX / innerWidth * 2 - 1,
    1 - event.clientY / innerHeight * 2), camera);
  const hit = ray.intersectObject(model.root, true)[0];
  return hit?.object === model.screen ? model.pixel(hit.uv) : null;
}
// Before OrbitControls gets it, which would turn the view
addEventListener("pointerdown", event => {
  if (event.target !== renderer.domElement || event.button) return;
  const pixel = screenPixel(event);
  if (!pixel) return;
  event.stopPropagation();
  touching = pixel;
  screen.touch(true, ...pixel);
}, true);
addEventListener("pointermove", event => {
  if (event.target !== renderer.domElement && !touching) return;
  const pixel = event.buttons && !touching ? null : screenPixel(event);
  renderer.domElement.style.cursor = pixel ? "pointer" : "";
  if (!touching) return;
  event.stopPropagation();
  if (pixel) screen.touch(true, ...(touching = pixel));
}, true);
addEventListener("pointerup", () => {
  if (!touching) return;
  screen.touch(false, ...touching);
  touching = null;
}, true);

// State

let state = { world: null, printer: null, ace: null }, socket, shownFiles = "";
let switching = false, resetting = false; // until the reply comes

function message(text) {
  $("message").textContent = text;
  $("message").hidden = !text;
}

function connect() {
  socket = new WebSocket(socketUrl("/state"));
  socket.binaryType = "arraybuffer";
  socket.onopen = () => { model.path.clear(); message(""); };
  socket.onmessage = event => {
    if (event.data instanceof ArrayBuffer) {
      model.path.add(event.data);
    } else {
      const data = JSON.parse(event.data);
      if (data.reply) { switching = resetting = false; message(data.reply.ok ? "" : data.reply.error); }
      else { state = data; showState(); }
    }
    touched();
  };
  socket.onclose = () => { switching = resetting = false; message(T.lost); setTimeout(connect, 2000); };
}
const order = (command, more) => socket.send(JSON.stringify({ command, ...more }));

function rows(id, entries) {
  $(id).replaceChildren(...entries.flatMap(([name, value, kind]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = value;
    if (kind) dd.className = kind;
    return [dt, dd];
  }));
}

function status({ printer }) {
  if (resetting) return T.resetting;
  if (!printer) return T.waiting;
  if (!printer.power) return T.off;
  if (printer.stick) return T.installing(printer.installed.length ? "LAN Tunnel" : "Rinkhals");
  if (!printer.booted) return T.starting;
  return printer.cable ? T.running : T.unplugged;
}

const shownBoxes = {}, GENERATIONS = { 1: "ACE Pro", 2: "ACE 2 Pro" };
function showBox(id, box, ace) {
  $(id).hidden = box > 0 && !ace.plugged;
  // New lines only when something is different: a click needs the button to stay
  const now = JSON.stringify({ ...ace, second: null });
  if (shownBoxes[id] === now) return;
  shownBoxes[id] = now;
  const lines = ace.slots.map((slot, i) => {
    const line = document.createElement("div"), dot = document.createElement("i");
    const name = document.createElement("span"), value = document.createElement("span");
    const hand = document.createElement("button"), loaded = slot.tip >= ace.head;
    hand.textContent = slot.empty ? T.new_spool : loaded ? T.unload : T.load;
    hand.onclick = () => slot.empty ? order("new_spool", { box, index: i })
      : order("load", { box, index: loaded ? null : i });
    line.className = "slot";
    dot.style.background = slot.empty ? "none" : `rgb(${slot.color})`;
    name.textContent = `${box * 4 + i + 1}  ${slot.empty ? T.empty : slot.type}`;
    value.textContent = slot.empty ? "" : `${number(slot.tip, 0)} mm`;
    line.append(dot, name, value, hand);
    return line;
  });
  const note = !ace.plugged || !ace.on_bus ? `${GENERATIONS[ace.generation]}, ${T.box_off}`
    : ace.dryer_status.status === "drying" ? `${GENERATIONS[ace.generation]}, ${T.drying(ace.temp)}` : GENERATIONS[ace.generation];
  $(id).replaceChildren(...lines, note);
}

function showState() {
  const { world, printer, ace } = state;
  $("status").textContent = status(state);
  if (state.printer?.model && $("model").textContent !== state.printer.model) {
    $("model").textContent = state.printer.model;
    document.title = `${state.printer.model}, emulated`;
  }
  const heater = (name, h) => [T[name], `${number(h.temp, 1)} °C, ${
    h.on || h.duty > 0.01 ? T.heating : h.off_for === null ? T.never
      : T.off_for(number(h.off_for, h.off_for < 10 ? 1 : 0))}`, h.on || h.duty > 0.01 ? "on" : ""];
  if (world) {
    rows("heaters", [heater("nozzle", world.nozzle), heater("bed", world.bed)]);
    const [x, y, y1, z] = world.axis;
    const stops = [["X", x], ["Y", y], ["Y1", y1], ["Z", z]].filter(a => a[1].stalled)
      .map(a => a[0]).join(" ");
    const speed = Math.round((printer?.speed ?? 1) * 100);
    const lag = Math.max(...world.mcu.map(m => m.lag)) * 1000;
    rows("motion", [
      ["X, Y, Z (mm)", [x, y, z].map(a => number(a.pos, 2)).join("  ")],
      [T.motors, world.axis.some(a => a.enabled) ? T.motors_on : T.motors_off],
      [T.stop, stops || "–", stops && "on"],
      [T.probe, world.strain > 0 ? T.touched : "–", world.strain > 0 && "on"],
      ...("knife" in world ? [[T.knife, world.knife ? T.pressed : T.cuts(world.cuts), world.knife && "on"]] : []),
      [T.lag, `${number(Math.max(0, lag), 1)} ms`, lag > 20 && "bad"],
      [T.speed, speed < 95 ? T.slow(speed) : "100 %", speed < 95 && "on"],
    ]);
  }
  if (ace) {
    showBox("box", 0, ace);
    showBox("box2", 1, ace.second);
  }
  const files = printer?.files ?? [];
  if (shownFiles !== (shownFiles = JSON.stringify(files))) {
    $("files").replaceChildren(...files.map(name => {
      const line = document.createElement("div"), text = document.createElement("span");
      const remove = document.createElement("button");
      line.className = "file";
      text.textContent = text.title = name;
      remove.textContent = "×";
      remove.title = remove.ariaLabel = T.remove(name);
      remove.onclick = () => { if (confirm(`${T.remove(name)}?`)) order("usb_remove", { name }); };
      line.append(text, remove);
      return line;
    }), files.length ? "" : T.no_files);
  }
  $("stick").textContent = printer?.usb ? T.stick_out : T.stick_in;
  $("stick").disabled = $("add").disabled = !printer?.power || !!printer.stick;
  $("cable").textContent = printer?.cable === false ? T.plug : T.unplug;
  $("power").disabled = $("reset").disabled = resetting || !printer;
  $("usb").textContent = ace?.plugged === false ? T.usb_in : T.usb_out;
  $("generation").textContent = T.to_generation(GENERATIONS[ace?.generation === 2 ? 1 : 2]);
  $("usb2").textContent = ace?.second.plugged ? T.usb2_out : T.usb2_in;
  const { tunnel } = state;
  $("control").textContent = switching ? T.switching
    : tunnel == null ? (state.busy ? T.by_busy : T.by_unknown) : tunnel ? T.by_server : T.by_printer;
  $("tunnel").textContent = tunnel ? T.give : T.take;
  $("tunnel").disabled = switching || tunnel == null;
  $("mainsail").hidden = !state.mainsail;
  if (state.mainsail) $("mainsail").href = `http://${location.hostname}:${state.mainsail}/`;
}
$("cable").onclick = () => order("cable", { on: state.printer?.cable === false });
$("usb").onclick = () => order("ace", { plugged: state.ace?.plugged === false });
// Both boxes: the two generations do not work together
$("generation").onclick = () => {
  const value = state.ace?.generation === 2 ? 1 : 2;
  for (const box of [0, 1]) order("generation", { box, value });
};
$("usb2").onclick = () => order("ace", { box: 1, plugged: !state.ace?.second.plugged });
$("tunnel").onclick = () => { order("tunnel", { on: !state.tunnel }); switching = true; showState(); };
$("power").onclick = () => { if (confirm(T.confirm)) order("power_cycle"); };
$("stick").onclick = () => order("usb", { on: !state.printer?.usb });

// Files for the USB stick, one after the other

function upload(file) {
  return new Promise((done, failed) => {
    const request = new XMLHttpRequest();
    request.open("PUT", "/upload");
    request.upload.onprogress = event => message(T.copying(file.name,
      Math.floor(event.loaded / (event.total || 1) * 100)));
    request.onload = () => request.status === 200 ? done(JSON.parse(request.response))
      : failed(Error(`${file.name}: ${request.status} ${request.statusText}`));
    request.onerror = () => failed(Error(T.lost));
    request.send(file);
  });
}
async function addFiles(list) {
  const files = [];
  try {
    for (const file of list) files.push({ file: await upload(file), name: file.name });
    if (files.length) order("usb_add", { files });
  } catch (e) {
    message(e.message);
  }
}
$("add").onclick = () => $("choose").click();
$("choose").onchange = async () => {
  await addFiles([...$("choose").files]);
  $("choose").value = "";
};
addEventListener("dragover", event => event.preventDefault());
addEventListener("drop", event => { event.preventDefault(); addFiles([...event.dataTransfer.files]); });

$("clear").onclick = () => order("clear_bed");
$("reset").onclick = () => {
  if (!confirm(T.confirm_reset)) return;
  order("reset");
  resetting = true;
  showState();
};

// Draws only when something has changed, and not more than 30 times per second

let last = 0;
function draw(now) {
  requestAnimationFrame(draw);
  if (now - last < 32) return;
  const seconds = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (!dirty) return;
  dirty = model.update(state, seconds); // fans turn on their own
  renderer.render(scene, camera);
}

resize();
look("printer");
showState();
connect();
requestAnimationFrame(draw);
