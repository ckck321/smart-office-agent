/* 3D 办公室场景：Three.js 本地内置（vendor/three.module.min.js，MIT），离线无 CDN。
   视觉：黄昏暖光的精致低多边形等距办公室（diorama）——深蓝灰环境、落地窗外
   暮色城市、暖色吊灯点缀、莫兰迪配色；全部几何/纹理程序化生成，无外部素材。
   岗位不固定：按当前线实际岗位动态生成工位/形象，增删岗位实时增减。
   动画状态全部由后端 /api/office/status 的真实状态驱动，绝不假忙碌：
   busy/attention/failed/celebrate/queued/idle/offline 各有对应动作与气泡。
   对外接口（app.js 调用）：MLAOffice.create(container, labelLayer, onError)，
   实例方法 setRoles(roles, lineName)/setActive/setEnabled/setMotion/resize。 */
import * as THREE from "./vendor/three.module.min.js";

const STATE_COLORS = {
  busy: 0x4caf7d, attention: 0xd9a04e, failed: 0xd95f57,
  celebrate: 0x9a7fd4, queued: 0x6a9fd8, idle: 0x93a5ba, offline: 0x66788c,
};
const STATE_TEXT = {
  busy: "忙碌中", attention: "需处理", failed: "失败待重试",
  celebrate: "刚完成", queued: "排队中", idle: "空闲", offline: "线已停止",
};
const ROLE_STYLE = { controller: "commander", research: "scholar",
  production: "maker", review: "inspector" };
const ROLE_COLOR = { controller: "#2f5fd0", research: "#1d9e75",
  production: "#f08c2e", review: "#d6455b" };
const PALETTE = ["#2f5fd0", "#1d9e75", "#f08c2e", "#d6455b", "#7c5cd6",
  "#0e9bb5", "#c9a227", "#5b8c3e", "#b565a7", "#4a6fa5"];
const FONT_STACK = '"Segoe UI Variable Text",Inter,"PingFang SC",'
  + '"Microsoft YaHei UI","Noto Sans SC",system-ui,sans-serif';
const AUTO_STYLES = ["headset", "glasses", "cap", "scarf", "bow", "visor",
  "bun", "spiky"];
const SKIN = [0xf3cfae, 0xe8b98d, 0xd69a6b, 0xb97e54];
const HAIR = [0x3b2d24, 0x23222a, 0x6e4b30, 0x8d929c, 0x54382a, 0x7a4a3a];
/* 场景统一色板：深蓝灰 + 暖木 + 哑光陶土/鼠尾草，克制低饱和 */
const C = {
  wall: 0x54627a, wallSide: 0x4a5870, wainscot: 0x3d4b63, skirt: 0x2c3850,
  trim: 0x2e3442, slab: 0x2a364c, ground: 0x222f45,
  wood: 0xa37c55, woodDark: 0x6b4f36, walnut: 0x5d4632,
  deskTop: 0xb08a5f, deskEdge: 0x8a6a47, metal: 0x333c4c, metalLight: 0x5a6a80,
  fabric: 0x46536b, sage: 0x7d8b74, cream: 0xe9e0cf, terracotta: 0xb07055,
  paper: 0xf4efe4, leafA: 0x4a7a56, leafB: 0x5f8f63, leafC: 0x3c6a4c,
  warmGlow: 0xffd9a0,
};

/* 四套氛围主题：setTheme(name) 即时切换（约 400ms 颜色渐变，不重建场景）。
   palette 为可染色材质键；lights/sky/rug 分别驱动光照、窗外天光、地毯纹理。 */
const THEMES = {
  ink: { // 黄昏墨蓝 + 暖灯（默认）
    palette: { wall: 0x54627a, wallSide: 0x4a5870, wainscot: 0x3d4b63,
      skirt: 0x2c3850, trim: 0x2e3442, slab: 0x2a364c, ground: 0x222f45,
      wood: 0xa37c55, woodDark: 0x6b4f36, walnut: 0x5d4632, walnutDark: 0x43301f,
      walnutLight: 0x7a5c40, deskTop: 0xb08a5f, deskEdge: 0x8a6a47,
      metal: 0x333c4c, metalLight: 0x5a6a80, fabric: 0x46536b, sage: 0x7d8b74,
      sageDark: 0x6b7a63, sageLight: 0x93a389, cream: 0xe9e0cf,
      terracotta: 0xb07055, terracottaDark: 0x955c44, paper: 0xf4efe4,
      leafA: 0x4a7a56, leafB: 0x5f8f63, leafC: 0x3c6a4c, warmGlow: 0xffd9a0,
      floorTint: 0xffffff, screenTint: 0xffffff, glow: 0xffc98a },
    lights: { bg: 0x1e2a3f, fog: 0x1e2a3f, hemiSky: 0x8fb0d8, hemiGround: 0x5a4636,
      hemiInt: 0.62, sun: 0xffb37a, sunInt: 2.5, sunPos: [6, 8.5, -11],
      pendant: 0xffd9a0, pendantInt: 10, fill: 0x7fa8d8, fillInt: 0.35,
      lamp: 0xffcf99, lampInt: 6, exposure: 1.12, bulbFactor: 1 },
    sky: { stops: ["#26355c", "#4c4a72", "#9a5f6d", "#d98a5f", "#eeb27a"],
      far: "#454e78", near: "#232c47", lit: "255,205,130", stars: 1, moon: true },
    rug: { base: "#33455e", border: "rgba(201,168,106,.75)",
      border2: "rgba(201,168,106,.35)", pattern: "rgba(160,185,215,.20)" },
    board: { bg: "#f4efe2", ink: "#2c3850", sub: "#6a7688" },
    plantScale: 1,
  },
  cloud: { // 明亮日光：浅墙、浅木、天光蓝白，灯光退居其次
    palette: { wall: 0xe9e4d8, wallSide: 0xdfe5e6, wainscot: 0xc7d2d6,
      skirt: 0xa8b8c0, trim: 0x7a8a96, slab: 0xbfccd4, ground: 0xd9e4ec,
      wood: 0xc4a173, woodDark: 0x9a7a56, walnut: 0x8a6a4f, walnutDark: 0x6e543c,
      walnutLight: 0xa58363, deskTop: 0xc2a075, deskEdge: 0xa8895f,
      metal: 0x5a6a7a, metalLight: 0x93a5b5, fabric: 0x8a9aab, sage: 0x9db09a,
      sageDark: 0x87997f, sageLight: 0xb2c2ae, cream: 0xf6f0e2,
      terracotta: 0xc08a6e, terracottaDark: 0xa8765a, paper: 0xffffff,
      leafA: 0x5f9166, leafB: 0x74a878, leafC: 0x4c7d58, warmGlow: 0xffe4b8,
      floorTint: 0xfff2e2, screenTint: 0xffffff, glow: 0xffe0b0 },
    lights: { bg: 0xd8e9f6, fog: 0xe2eef8, hemiSky: 0xffffff, hemiGround: 0xc9d4dc,
      hemiInt: 1.12, sun: 0xfff4e0, sunInt: 2.7, sunPos: [7, 13, -6],
      pendant: 0xffe9c4, pendantInt: 2.2, fill: 0xcfe4ff, fillInt: 0.55,
      lamp: 0xffdfae, lampInt: 0.6, exposure: 1.04, bulbFactor: 0.18 },
    sky: { stops: ["#4f96d6", "#7fb8e8", "#b5dcf4", "#e8f2e4", "#fdf3d8"],
      far: "#9dbfd8", near: "#6d90ae", lit: "255,246,220", stars: 0, moon: false },
    rug: { base: "#8299ab", border: "rgba(246,240,226,.85)",
      border2: "rgba(246,240,226,.45)", pattern: "rgba(255,255,255,.28)" },
    board: { bg: "#ffffff", ink: "#33465e", sub: "#7a8a9a" },
    plantScale: 0.96,
  },
  forest: { // 深绿墙 + 暖木 + 绿植茂盛，氛围光偏暖绿
    palette: { wall: 0x33503f, wallSide: 0x2c4636, wainscot: 0x243b2d,
      skirt: 0x1a2c21, trim: 0x20342a, slab: 0x1f3328, ground: 0x16241c,
      wood: 0xa37c55, woodDark: 0x6b4f36, walnut: 0x5d4632, walnutDark: 0x43301f,
      walnutLight: 0x7a5c40, deskTop: 0xb08a5f, deskEdge: 0x8a6a47,
      metal: 0x2f3d36, metalLight: 0x5a7062, fabric: 0x3f5548, sage: 0x6a7d5a,
      sageDark: 0x596b4a, sageLight: 0x80936e, cream: 0xe9e0cf,
      terracotta: 0xb07055, terracottaDark: 0x955c44, paper: 0xf4efe4,
      leafA: 0x3f7d4c, leafB: 0x54945a, leafC: 0x2f6a40, warmGlow: 0xffd9a0,
      floorTint: 0xf2e8d8, screenTint: 0xf4fff2, glow: 0xffd9a0 },
    lights: { bg: 0x16241d, fog: 0x18281f, hemiSky: 0x9fc4a8, hemiGround: 0x4a3d2c,
      hemiInt: 0.58, sun: 0xffd9a8, sunInt: 2.2, sunPos: [6, 8, -11],
      pendant: 0xffcf99, pendantInt: 12, fill: 0x8ab89a, fillInt: 0.35,
      lamp: 0xffcf99, lampInt: 7, exposure: 1.12, bulbFactor: 1.1 },
    sky: { stops: ["#1d3a34", "#2c5548", "#5a7a5c", "#c98a5a", "#e8b27a"],
      far: "#2c4a3c", near: "#17281f", lit: "255,214,140", stars: 0.7, moon: true },
    rug: { base: "#2c4638", border: "rgba(201,168,106,.7)",
      border2: "rgba(201,168,106,.32)", pattern: "rgba(170,205,175,.20)" },
    board: { bg: "#f2ecd8", ink: "#243b2d", sub: "#687a68" },
    plantScale: 1.16,
  },
  sunset: { // 落日橙紫斜射 + 暖灰紫墙面
    palette: { wall: 0x6e5c72, wallSide: 0x62526a, wainscot: 0x4e4058,
      skirt: 0x3a2f47, trim: 0x3d3249, slab: 0x3a2f4c, ground: 0x2c2340,
      wood: 0xab7f57, woodDark: 0x74543c, walnut: 0x644832, walnutDark: 0x483322,
      walnutLight: 0x82603f, deskTop: 0xba8f62, deskEdge: 0x93704b,
      metal: 0x3c354e, metalLight: 0x6a5f7e, fabric: 0x55486a, sage: 0x8a6f78,
      sageDark: 0x755d66, sageLight: 0x9e858c, cream: 0xf0e2d2,
      terracotta: 0xba7a5c, terracottaDark: 0x9e6449, paper: 0xf7efe2,
      leafA: 0x4a7a56, leafB: 0x5f8f63, leafC: 0x3c6a4c, warmGlow: 0xffc98a,
      floorTint: 0xffe8d8, screenTint: 0xfff4e8, glow: 0xffb37a },
    lights: { bg: 0x2e2438, fog: 0x332842, hemiSky: 0xc4a8c8, hemiGround: 0x5a4038,
      hemiInt: 0.62, sun: 0xff9a5c, sunInt: 2.4, sunPos: [10, 4.2, -11],
      pendant: 0xffb37a, pendantInt: 14, fill: 0xa88ac8, fillInt: 0.35,
      lamp: 0xffb98a, lampInt: 6, exposure: 1.05, bulbFactor: 1 },
    sky: { stops: ["#382a5e", "#6e4072", "#b85a68", "#d98a63", "#ffb37a"],
      far: "#4c3a66", near: "#2a1f42", lit: "255,205,140", stars: 0.85, moon: true },
    rug: { base: "#4c3f5e", border: "rgba(232,168,106,.75)",
      border2: "rgba(232,168,106,.35)", pattern: "rgba(205,175,220,.20)" },
    board: { bg: "#f6ecdc", ink: "#3d3249", sub: "#7e7089" },
    plantScale: 1,
  },
};
let ACTIVE_OFFICE = null; // 单实例：几何辅助函数借此解析主题色键（字符串颜色）

function hashStr(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return Math.abs(h);
}
function mulberry(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
/* 岗位原色降饱和成莫兰迪系，用于 3D 服装/家具点缀（气泡保留原色作识别） */
function soften(hex) {
  const c = new THREE.Color(hex);
  const hsl = {};
  c.getHSL(hsl);
  c.setHSL(hsl.h, Math.min(hsl.s * 0.52, 0.42),
    THREE.MathUtils.clamp(hsl.l, 0.4, 0.56));
  return c.getHex();
}
function shade(hex, f) {
  const c = new THREE.Color(hex);
  c.multiplyScalar(f);
  return c.getHex();
}
function resolveLook(role) {
  const avatar = role.avatar || {};
  let style = avatar.style && avatar.style !== "auto" ? avatar.style
    : ROLE_STYLE[role.role] || null;
  const seed = hashStr(String(role.role || "") + "|" + String(role.name || ""));
  if (!style) style = AUTO_STYLES[seed % AUTO_STYLES.length];
  const color = avatar.color || ROLE_COLOR[role.role] || PALETTE[seed % PALETTE.length];
  const hairKind = { commander: "bun", scholar: "long", maker: "short",
    inspector: "bob", bun: "bun", spiky: "spiky" }[style]
    || ["ponytail", "short", "bob", "bun"][(seed >> 5) % 4];
  return { style, color, soft: soften(color), skin: SKIN[seed % SKIN.length],
           hair: HAIR[(seed >> 3) % HAIR.length], hairKind, seed,
           pants: [0x3c4658, 0x55483c, 0x46525e, 0x4c4250][(seed >> 7) % 4] };
}
function busyKind(role, style) {
  if (role.role === "controller" || style === "commander") return "command";
  if (role.role === "research" || style === "scholar" || style === "glasses") return "read";
  if (role.role === "review" || style === "inspector") return "stamp";
  if (role.role === "production" || style === "maker") return "make";
  return "type";
}
const clamp = THREE.MathUtils.clamp;
const lerp = THREE.MathUtils.lerp;
function smooth(a, b, x) {
  const t = clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
}
/* 事件包络：在 [a,b] 升起、[c,d] 落下，用于偶发动作（喝水/伸懒腰） */
function envelope(x, a, b, c, d) { return smooth(a, b, x) * (1 - smooth(c, d, x)); }

/* ---------- 共享几何/材质缓存：8 岗+场景复用，控制 draw call 与显存 ---------- */
const GEO_CACHE = new Map();
const MAT_CACHE = new Map();
function cachedGeo(key, make) {
  let g = GEO_CACHE.get(key);
  if (!g) { g = make(); g.userData.shared = true; GEO_CACHE.set(key, g); }
  return g;
}
function cachedMat(key, make) {
  let m = MAT_CACHE.get(key);
  if (!m) { m = make(); m.userData.shared = true; MAT_CACHE.set(key, m); }
  return m;
}
function mat(color, rough, metal) {
  if (typeof color === "string") return ACTIVE_OFFICE.tmat(color, rough, metal);
  const r = rough == null ? 0.85 : rough, mt = metal || 0;
  return cachedMat(`m${color}|${r}|${mt}`, () =>
    new THREE.MeshStandardMaterial({ color, roughness: r, metalness: mt }));
}
function emissiveMat(color, intensity) {
  if (typeof color === "string") return ACTIVE_OFFICE.temissive(color, intensity);
  return cachedMat(`e${color}|${intensity}`, () =>
    new THREE.MeshStandardMaterial({ color: 0x2a2418, emissive: color,
      emissiveIntensity: intensity, roughness: 0.6 }));
}
const UNIT_BOX = () => cachedGeo("unitBox", () => new THREE.BoxGeometry(1, 1, 1));
function place(parent, geo, material, x, y, z, o) {
  const m = new THREE.Mesh(geo, material);
  m.position.set(x || 0, y || 0, z || 0);
  if (o) {
    if (o.rx) m.rotation.x = o.rx;
    if (o.ry) m.rotation.y = o.ry;
    if (o.rz) m.rotation.z = o.rz;
    if (o.sx || o.sy || o.sz) m.scale.set(o.sx || 1, o.sy || 1, o.sz || 1);
    m.castShadow = !!o.cast;
    m.receiveShadow = !!o.recv;
  }
  parent.add(m);
  return m;
}
function box(parent, w, h, d, color, x, y, z, o) {
  const m = place(parent, UNIT_BOX(), (o && o.material) || mat(color, o && o.rough, o && o.metal),
    x, y, z, o);
  m.scale.set(w, h, d);
  return m;
}
/* 圆角盒（Extrude 圆角矩形+倒角）：桌面/坐垫/靠背/沙发垫的精致感来源 */
function rboxGeo(w, h, d, r) {
  return cachedGeo(`rb${w}|${h}|${d}|${r}`, () => {
    const rr = Math.min(r, w / 2 - 0.001, h / 2 - 0.001, d / 2 - 0.001);
    const s = new THREE.Shape();
    const x = -w / 2 + rr, y = -h / 2 + rr, W = w - rr * 2, H = h - rr * 2;
    s.moveTo(x, y - rr + rr);
    s.moveTo(-w / 2 + rr, -h / 2);
    s.lineTo(w / 2 - rr, -h / 2); s.quadraticCurveTo(w / 2, -h / 2, w / 2, -h / 2 + rr);
    s.lineTo(w / 2, h / 2 - rr); s.quadraticCurveTo(w / 2, h / 2, w / 2 - rr, h / 2);
    s.lineTo(-w / 2 + rr, h / 2); s.quadraticCurveTo(-w / 2, h / 2, -w / 2, h / 2 - rr);
    s.lineTo(-w / 2, -h / 2 + rr); s.quadraticCurveTo(-w / 2, -h / 2, -w / 2 + rr, -h / 2);
    const depth = Math.max(d - rr * 1.6, 0.005);
    const g = new THREE.ExtrudeGeometry(s, { depth, bevelEnabled: true,
      bevelThickness: rr * 0.8, bevelSize: rr * 0.8, bevelSegments: 2,
      curveSegments: 6 });
    g.translate(0, 0, -depth / 2);
    return g;
  });
}
function rbox(parent, w, h, d, r, color, x, y, z, o) {
  return place(parent, rboxGeo(w, h, d, r),
    (o && o.material) || mat(color, o && o.rough, o && o.metal), x, y, z, o);
}
function cyl(parent, rt, rb, h, color, x, y, z, o) {
  const seg = (o && o.seg) || 14;
  const g = cachedGeo(`cy${rt}|${rb}|${h}|${seg}`,
    () => new THREE.CylinderGeometry(rt, rb, h, seg));
  return place(parent, g, (o && o.material) || mat(color, o && o.rough, o && o.metal),
    x, y, z, o);
}
function sph(parent, r, color, x, y, z, o) {
  /* 小球体（眼/纽扣/鼻/耳）降分段：r≤0.05 用 10×8，r≤0.09 用 14×10 */
  const seg = r <= 0.05 ? [10, 8] : r <= 0.09 ? [14, 10] : [20, 14];
  const g = cachedGeo(`sp${r}|${seg[0]}`, () =>
    new THREE.SphereGeometry(r, seg[0], seg[1]));
  return place(parent, g, (o && o.material) || mat(color, o && o.rough, o && o.metal),
    x, y, z, o);
}
function capsule(parent, r, len, color, x, y, z, o) {
  const g = cachedGeo(`ca${r}|${len}`,
    () => new THREE.CapsuleGeometry(r, len, 4, 12));
  return place(parent, g, (o && o.material) || mat(color, o && o.rough, o && o.metal),
    x, y, z, o);
}
function torus(parent, r, tube, color, x, y, z, o) {
  const arc = (o && o.arc) || Math.PI * 2;
  const g = cachedGeo(`to${r}|${tube}|${arc}`,
    () => new THREE.TorusGeometry(r, tube, r < 0.08 ? 6 : 8,
      r < 0.08 ? 14 : 20, arc));
  return place(parent, g, (o && o.material) || mat(color, o && o.rough, o && o.metal),
    x, y, z, o);
}
function plane(parent, w, h, material, x, y, z, o) {
  const g = cachedGeo(`pl${w}|${h}`, () => new THREE.PlaneGeometry(w, h));
  return place(parent, g, material, x, y, z, o);
}
function leafGeo() {
  return cachedGeo("leaf", () => {
    const s = new THREE.Shape();
    s.moveTo(0, 0);
    s.quadraticCurveTo(0.14, 0.16, 0, 0.46);
    s.quadraticCurveTo(-0.14, 0.16, 0, 0);
    return new THREE.ShapeGeometry(s, 8);
  });
}
function leafMat(color) { // color 为主题键 leafA/B/C
  return ACTIVE_OFFICE.tmat(color, 0.9, 0, THREE.DoubleSide);
}

if (typeof CanvasRenderingContext2D !== "undefined" &&
    !CanvasRenderingContext2D.prototype.roundRect) {
  CanvasRenderingContext2D.prototype.roundRect = function (x, y, w, h) {
    this.rect(x, y, w, h); return this;
  };
}
function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  const ctx = c.getContext("2d");
  draw(ctx, w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { canvas: c, ctx, texture: t };
}
/* 木地板：哑光暖木拼板 + 木纹细线（程序纹理） */
function woodTexture() {
  return canvasTexture(512, 512, (ctx, w, h) => {
    const rnd = mulberry(712367);
    ctx.fillStyle = "#8a6849"; ctx.fillRect(0, 0, w, h);
    const rows = 6, rh = h / rows;
    for (let i = 0; i < rows; i++) {
      const tone = 0.9 + rnd() * 0.2;
      ctx.fillStyle = `rgb(${138 * tone | 0},${104 * tone | 0},${73 * tone | 0})`;
      ctx.fillRect(0, i * rh, w, rh);
      for (let g = 0; g < 26; g++) { // 木纹
        ctx.strokeStyle = `rgba(80,55,32,${0.05 + rnd() * 0.09})`;
        ctx.lineWidth = 1 + rnd() * 1.4;
        ctx.beginPath();
        const gy = i * rh + rnd() * rh;
        ctx.moveTo(0, gy);
        ctx.bezierCurveTo(w * 0.3, gy + (rnd() - 0.5) * 7,
          w * 0.7, gy + (rnd() - 0.5) * 7, w, gy + (rnd() - 0.5) * 4);
        ctx.stroke();
      }
      ctx.fillStyle = "rgba(52,34,20,.55)";
      ctx.fillRect(0, i * rh, w, 2);
      ctx.fillRect((i * 197 + 80) % w, i * rh, 2, rh); // 拼缝错位
      ctx.fillStyle = "rgba(255,230,200,.06)";
      ctx.fillRect(0, i * rh + 2, w, 3);
    }
  });
}
/* 地毯：深蓝灰底 + 细边框 + 菱形暗纹 */
function rugTexture(theme) {
  const R = (theme || THEMES.ink).rug;
  return canvasTexture(512, 384, (ctx, w, h) => {
    ctx.fillStyle = R.base; ctx.fillRect(0, 0, w, h);
    const rnd = mulberry(99173);
    for (let i = 0; i < 2600; i++) { // 织物噪点
      ctx.fillStyle = `rgba(255,255,255,${rnd() * 0.045})`;
      ctx.fillRect(rnd() * w, rnd() * h, 2, 2);
    }
    ctx.strokeStyle = R.border; ctx.lineWidth = 3;
    ctx.strokeRect(18, 18, w - 36, h - 36);
    ctx.strokeStyle = R.border2; ctx.lineWidth = 1.5;
    ctx.strokeRect(30, 30, w - 60, h - 60);
    ctx.strokeStyle = R.pattern; ctx.lineWidth = 2;
    for (let ix = 0; ix < 6; ix++) for (let iy = 0; iy < 4; iy++) {
      const cx = 72 + ix * 74, cy = 62 + iy * 86;
      ctx.beginPath();
      ctx.moveTo(cx, cy - 24); ctx.lineTo(cx + 24, cy);
      ctx.lineTo(cx, cy + 24); ctx.lineTo(cx - 24, cy);
      ctx.closePath(); ctx.stroke();
    }
  });
}
/* 窗外暮色：渐变天光 + 星 + 月 + 两层城市剪影 + 万家灯火 */
function skyTexture(theme) {
  const S = (theme || THEMES.ink).sky;
  return canvasTexture(1400, 640, (ctx, w, h) => {
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, S.stops[0]);
    grad.addColorStop(0.38, S.stops[1]);
    grad.addColorStop(0.62, S.stops[2]);
    grad.addColorStop(0.8, S.stops[3]);
    grad.addColorStop(1, S.stops[4]);
    ctx.fillStyle = grad; ctx.fillRect(0, 0, w, h);
    const rnd = mulberry(20261229);
    for (let i = 0; i < 130 * S.stars; i++) { // 星（上半部）
      const y = rnd() * h * 0.45;
      ctx.fillStyle = `rgba(255,250,235,${0.25 + rnd() * 0.6 * (1 - y / (h * 0.5))})`;
      ctx.beginPath(); ctx.arc(rnd() * w, y, rnd() * 1.5 + 0.4, 0, 7); ctx.fill();
    }
    // 月亮 / 日轮（右上）
    if (!S.moon) {
      const sg = ctx.createRadialGradient(w*0.84,h*0.2,4,w*0.84,h*0.2,120);
      sg.addColorStop(0,"rgba(255,246,220,.95)");
      sg.addColorStop(0.25,"rgba(255,240,200,.55)");
      sg.addColorStop(1,"rgba(255,240,200,0)");
      ctx.fillStyle = sg; ctx.fillRect(w*0.84-130,h*0.2-130,260,260);
    }
    ctx.fillStyle = S.moon ? "#f6ecd2" : "#fff6dc";
    ctx.beginPath(); ctx.arc(w * 0.86, h * 0.16, 26, 0, 7); ctx.fill();
    ctx.fillStyle = "rgba(246,236,210,.18)";
    ctx.beginPath(); ctx.arc(w * 0.86, h * 0.16, 46, 0, 7); ctx.fill();
    if (S.moon) {
      ctx.fillStyle = S.stops[0];
      ctx.beginPath(); ctx.arc(w * 0.86 + 13, h * 0.16 - 7, 22, 0, 7); ctx.fill();
    }
    const skyline = (baseY, color, minH, maxH, litAlpha, seed) => {
      const r = mulberry(seed);
      let x = -20;
      ctx.fillStyle = color;
      while (x < w + 20) {
        const bw = 46 + r() * 96;
        const bh = minH + r() * (maxH - minH);
        ctx.fillRect(x, baseY - bh, bw, bh + (h - baseY));
        if (r() > 0.72) ctx.fillRect(x + bw * 0.42, baseY - bh - 16, 3, 16); // 天线
        // 亮窗
        for (let wy = baseY - bh + 12; wy < baseY - 8; wy += 15) {
          for (let wx = x + 7; wx < x + bw - 9; wx += 13) {
            if (r() > 0.52) {
              ctx.fillStyle = `rgba(${S.lit},${litAlpha * (0.5 + r() * 0.5)})`;
              ctx.fillRect(wx, wy, 5, 7);
            }
          }
        }
        ctx.fillStyle = color;
        x += bw + 3 + r() * 14;
      }
    };
    skyline(h * 0.86, S.far, 90, 250, S.stars ? 0.5 : 0.12, 5150);
    skyline(h * 1.0, S.near, 70, 210, S.stars ? 0.95 : 0.2, 8848);
  });
}
/* 键盘键帽纹理（克制：深灰底 + 浅灰键帽 + 一颗岗位色回车键由调用方着色覆盖） */
function keyboardTexture() {
  return canvasTexture(512, 176, (ctx, w, h) => {
    ctx.fillStyle = "#2b3342"; ctx.fillRect(0, 0, w, h);
    const rows = 5, cols = 15, kw = w / cols, kh = h / rows;
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      if (r === rows - 1 && c > 3 && c < 11) continue; // 空格键
      const tone = 62 + ((r * 7 + c * 13) % 14);
      ctx.fillStyle = `rgb(${tone + 14},${tone + 22},${tone + 38})`;
      ctx.beginPath();
      ctx.roundRect(c * kw + 3, r * kh + 3, kw - 6, kh - 6, 5);
      ctx.fill();
      ctx.fillStyle = "rgba(255,255,255,.14)";
      ctx.fillRect(c * kw + 6, r * kh + 5, kw - 12, 2);
    }
    ctx.fillStyle = "#4a586e";
    ctx.beginPath(); ctx.roundRect(4 * kw + 3, 4 * kh + 3, 7 * kw - 6, kh - 6, 5); ctx.fill();
  });
}
/* 墙面挂画：抽象山峦/日落（莫兰迪） */
function posterTexture(variant) {
  return canvasTexture(256, 320, (ctx, w, h) => {
    ctx.fillStyle = variant ? "#e6dcc8" : "#dfe3da"; ctx.fillRect(0, 0, w, h);
    if (variant === 0) {
      ctx.fillStyle = "#d9a05f";
      ctx.beginPath(); ctx.arc(w * 0.5, h * 0.38, 46, 0, 7); ctx.fill();
      const hills = ["#8a9a7d", "#64755f", "#43543f"];
      hills.forEach((c, i) => {
        ctx.fillStyle = c;
        ctx.beginPath();
        ctx.moveTo(0, h * (0.55 + i * 0.13));
        ctx.quadraticCurveTo(w * 0.35, h * (0.38 + i * 0.15), w * 0.62, h * (0.55 + i * 0.13));
        ctx.quadraticCurveTo(w * 0.85, h * (0.66 + i * 0.1), w, h * (0.58 + i * 0.13));
        ctx.lineTo(w, h); ctx.lineTo(0, h); ctx.fill();
      });
    } else {
      const arcs = ["#b07055", "#d9a05f", "#7d8b74", "#54627a"];
      arcs.forEach((c, i) => {
        ctx.strokeStyle = c; ctx.lineWidth = 17;
        ctx.beginPath();
        ctx.arc(w / 2, h * 0.72, 96 - i * 24, Math.PI, 0);
        ctx.stroke();
      });
      ctx.fillStyle = "#43543f"; ctx.fillRect(24, h * 0.72, w - 48, 5);
    }
  });
}
/* 柔光圆盘（状态光晕/灯光池/传递光点共用，靠材质颜色染色） */
function glowTexture() {
  return canvasTexture(128, 128, (ctx, w, h) => {
    const g = ctx.createRadialGradient(64, 64, 2, 64, 64, 62);
    g.addColorStop(0, "rgba(255,255,255,.95)");
    g.addColorStop(0.4, "rgba(255,255,255,.42)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
  });
}
/* 状态小图标精灵：感叹号（提醒/失败）/ 星（庆祝）/ Z（离线） */
function glyphTexture(kind, color) {
  return canvasTexture(128, 128, (ctx) => {
    ctx.clearRect(0, 0, 128, 128);
    ctx.fillStyle = "rgba(24,34,52,.88)";
    ctx.beginPath(); ctx.arc(64, 64, 52, 0, 7); ctx.fill();
    ctx.strokeStyle = color; ctx.lineWidth = 5;
    ctx.beginPath(); ctx.arc(64, 64, 52, 0, 7); ctx.stroke();
    ctx.fillStyle = color;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    if (kind === "star") {
      ctx.font = "64px sans-serif";
      ctx.fillText("★", 64, 68);
    } else {
      ctx.font = "bold 72px sans-serif";
      ctx.fillText(kind === "z" ? "Z" : "!", 64, 68);
    }
  });
}

/* 实例化合并：同几何多实例一次绘制（书脊/叶片/串灯/椅脚），可带实例色 */
function instanced(parent, geo, material, items, cast) {
  const mesh = new THREE.InstancedMesh(geo, material, items.length);
  const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(),
    e = new THREE.Euler(), v = new THREE.Vector3(), sc = new THREE.Vector3();
  items.forEach((it, i) => {
    e.set(it.r ? it.r[0] : 0, it.r ? it.r[1] : 0, it.r ? it.r[2] : 0,
      it.order || "XYZ");
    q.setFromEuler(e);
    v.set(it.p[0], it.p[1], it.p[2]);
    if (Array.isArray(it.s)) sc.set(it.s[0], it.s[1], it.s[2]);
    else sc.setScalar(it.s || 1);
    m4.compose(v, q, sc);
    mesh.setMatrixAt(i, m4);
    if (it.color != null) mesh.setColorAt(i, new THREE.Color(it.color));
  });
  mesh.castShadow = !!cast;
  mesh.receiveShadow = true;
  parent.add(mesh);
  return mesh;
}
const INSTANCED_MAT = () => cachedMat("instancedWhite", () =>
  new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.88 }));

class Office3D {
  constructor(container, labelLayer, onError) {
    this.container = container;
    this.labelLayer = labelLayer;
    this.motion = true;
    this.active = false;
    this.enabled = true;
    this.dirty = true;
    this.roles = [];
    this.actors = [];
    this.packets = [];
    this._themedExtra = [];
    this._plants = [];
    this._leafMeshes = [];
    this.signature = "";
    this.lineName = "";
    this.baseAzimuth = 0.52; this.basePolar = 1.04;
    this.azimuth = this.baseAzimuth; this.polar = this.basePolar;
    this.distance = 13;
    this.targetAzimuth = this.baseAzimuth; this.targetPolar = this.basePolar;
    this.targetDistance = 13; this.baseDistance = 13; this.userDistance = null;
    this.camTarget = new THREE.Vector3(0, 0.9, 0.1);
    this.baseTarget = new THREE.Vector3(0, 0.9, 0.1);
    this.focusActor = null;
    this.lastInteract = 0;
    this._patrolCenter = null; this._patrolStart = 0;
    this._azimuthBeforeFocus = null;
    this._handoff = { finishers: [], starters: [] };
    this.pointers = new Map();
    this._downAt = null;
    /* 主题：初始读 documentElement.dataset.theme，之后由 app.js 调 setTheme */
    const initialTheme = (typeof document !== "undefined" &&
      document.documentElement.dataset.theme) || "ink";
    this.theme = THEMES[initialTheme] ? initialTheme : "ink";
    this.palette = THEMES[this.theme].palette;
    this._tmatCache = new Map();
    this._themedExtra = [];
    this._plants = [];
    this._leafMeshes = [];
    this._skyTex = {}; this._rugTex = {};
    this._themeAnim = null; this._pendingTexSwap = null;
    ACTIVE_OFFICE = this;
    try {
      this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    } catch (e) {
      if (onError) onError(e);
      throw e;
    }
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.6));
    this.renderer.shadowMap.enabled = true;
    /* Three 0.188 已移除 PCFSoftShadowMap（会打控制台警告并回退），
       用 PCFShadowMap + shadow.radius 获得柔和边缘 */
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.12;
    container.appendChild(this.renderer.domElement);
    this.renderer.domElement.addEventListener("webglcontextlost", (ev) => {
      ev.preventDefault();
      if (onError) onError(new Error("WebGL 上下文丢失"));
    });
    this.renderer.domElement.className = "office3d-canvas";
    this.renderer.domElement.setAttribute("aria-label",
      "3D 办公室场景，可拖动旋转、滚轮缩放、点击工位推近查看");
    this.renderer.domElement.tabIndex = 0;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x1e2a3f);
    this.scene.fog = new THREE.Fog(0x1e2a3f, 30, 62);
    this.camera = new THREE.PerspectiveCamera(40, 1.6, 0.1, 120);

    /* 光影层次：暮色环境光 + 窗外暖阳（唯一阴影光）+ 吊灯暖点光 + 冷色补光 */
    this.hemi = new THREE.HemisphereLight(0x8fb0d8, 0x5a4636, 0.62);
    this.scene.add(this.hemi);
    const sun = new THREE.DirectionalLight(0xffb37a, 2.5);
    sun.position.set(6, 8.5, -11);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.bias = -0.0004;
    sun.shadow.normalBias = 0.025;
    sun.shadow.radius = 4;
    this.scene.add(sun);
    this.sun = sun;
    this.pendantLights = [];
    for (let i = 0; i < 2; i++) {
      const p = new THREE.PointLight(0xffd9a0, 10, 13, 1.9);
      p.position.set(i ? 2.6 : -2.6, 3.05, 0.4);
      this.scene.add(p);
      this.pendantLights.push(p);
    }
    const fill = new THREE.DirectionalLight(0x7fa8d8, 0.35);
    fill.position.set(-5, 4.5, 9);
    fill.castShadow = false; // 冷补光不投阴影，避免第二套阴影图
    fill.target.position.set(0, 0.9, 0);
    this.scene.add(fill);
    this.scene.add(fill.target);
    this.fillLight = fill;
    const lampLight = new THREE.PointLight(0xffcf99, 6, 8, 1.9);
    this.scene.add(lampLight);
    this.lampLight = lampLight;

    /* 共享纹理（跨重建复用，不随房间释放） */
    this.tex = {
      wood: woodTexture(),
      keyboard: keyboardTexture(), glow: glowTexture(),
      poster0: posterTexture(0), poster1: posterTexture(1),
      bangAmber: glyphTexture("bang", "#d9a04e"),
      bangRed: glyphTexture("bang", "#e07a6e"),
      star: glyphTexture("star", "#ffd98a"),
      zzz: glyphTexture("z", "#93a5ba"),
    };
    this.tex.wood.texture.wrapS = this.tex.wood.texture.wrapT = THREE.RepeatWrapping;

    this.roomGroup = new THREE.Group();
    this.scene.add(this.roomGroup);
    this._applyLights(THEMES[this.theme], 1);
    this.startedAt = performance.now();
    this._bindPointer();
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(container);
    this.resize();
    this._loop = this._loop.bind(this);
    requestAnimationFrame(this._loop);
  }

  /* ---- 主题氛围：tmat/temissive 为可染色材质，setTheme 渐变切换不重建 ---- */
  tmat(key, rough, metal, side) {
    const r = rough == null ? 0.85 : rough, mt = metal || 0;
    const ck = `${key}|${r}|${mt}|${side || 0}`;
    let entry = this._tmatCache.get(ck);
    if (!entry) {
      const m = new THREE.MeshStandardMaterial({
        color: this.palette[key], roughness: r, metalness: mt,
        side: side || THREE.FrontSide });
      m.userData.shared = true; // 跨房间重建复用，不随房间释放
      entry = { mat: m, colorKey: key };
      this._tmatCache.set(ck, entry);
    }
    return entry.mat;
  }
  temissive(key, intensity) {
    const ck = `e:${key}|${intensity}`;
    let entry = this._tmatCache.get(ck);
    if (!entry) {
      const m = new THREE.MeshStandardMaterial({ color: 0x2a2418,
        emissive: this.palette[key],
        emissiveIntensity: intensity * THEMES[this.theme].lights.bulbFactor,
        roughness: 0.6 });
      m.userData.shared = true;
      entry = { mat: m, emissiveKey: key, baseInt: intensity };
      this._tmatCache.set(ck, entry);
    }
    return entry.mat;
  }
  registerThemed(material, opts) {
    this._themedExtra.push(Object.assign({ mat: material }, opts));
    return material;
  }
  _skyTexture(name) {
    if (!this._skyTex[name]) this._skyTex[name] = skyTexture(THEMES[name]);
    return this._skyTex[name];
  }
  _rugTexture(name) {
    if (!this._rugTex[name]) this._rugTex[name] = rugTexture(THEMES[name]);
    return this._rugTex[name];
  }
  _applyLights(theme, k, from) {
    const L = theme.lights;
    const mix = (colorObj, hex) => {
      if (k >= 1 || !from) colorObj.setHex(hex);
      else colorObj.copy(from.get(colorObj)).lerp(new THREE.Color(hex), k);
    };
    const num = (obj, prop, val) => {
      obj[prop] = (k >= 1 || !from) ? val
        : lerp(from.get(obj)[prop], val, k);
    };
    mix(this.scene.background, L.bg);
    mix(this.scene.fog.color, L.fog);
    mix(this.hemi.color, L.hemiSky); mix(this.hemi.groundColor, L.hemiGround);
    num(this.hemi, "intensity", L.hemiInt);
    mix(this.sun.color, L.sun); num(this.sun, "intensity", L.sunInt);
    if (k >= 1 || !from) this.sun.position.set(...L.sunPos);
    else this.sun.position.lerpVectors(from.get(this.sun).pos,
      new THREE.Vector3(...L.sunPos), k);
    this.pendantLights.forEach((p) => {
      mix(p.color, L.pendant); num(p, "intensity", L.pendantInt);
    });
    mix(this.fillLight.color, L.fill); num(this.fillLight, "intensity", L.fillInt);
    mix(this.lampLight.color, L.lamp); num(this.lampLight, "intensity", L.lampInt);
    num(this.renderer, "toneMappingExposure", L.exposure);
  }
  /* app.js 主题切换时调用；name ∈ ink/cloud/forest/sunset。
     约 400ms 颜色渐变：材质/光照/雾/曝光插值，窗外与地毯纹理在中点换图。 */
  setTheme(name) {
    if (!THEMES[name] || name === this.theme && !this._themeAnim) {
      if (THEMES[name]) this.theme = name;
      return;
    }
    this.theme = name;
    const theme = THEMES[name];
    this.palette = theme.palette;
    const entries = [...this._tmatCache.values(), ...this._themedExtra];
    const fromMats = entries.map((e) => ({
      color: e.mat.color ? e.mat.color.clone() : null,
      emissive: e.mat.emissive ? e.mat.emissive.clone() : null,
      intensity: e.mat.emissiveIntensity,
    }));
    const fromLights = new Map();
    const snap = (obj, extra) => fromLights.set(obj,
      Object.assign({ intensity: obj.intensity }, extra || {}));
    [this.scene.background, this.scene.fog.color, this.hemi.color,
     this.hemi.groundColor, this.sun.color, this.fillLight.color,
     this.lampLight.color, ...this.pendantLights.map((p) => p.color),
    ].forEach((c) => fromLights.set(c, c.clone()));
    snap(this.hemi); snap(this.sun, { pos: this.sun.position.clone() });
    snap(this.fillLight); snap(this.lampLight);
    this.pendantLights.forEach((p) => snap(p));
    fromLights.set(this.renderer,
      { toneMappingExposure: this.renderer.toneMappingExposure });
    const apply = (k) => {
      entries.forEach((e, i) => {
        if (e.colorKey && e.mat.color) {
          e.mat.color.copy(fromMats[i].color)
            .lerp(new THREE.Color(theme.palette[e.colorKey]), k);
        }
        if (e.emissiveKey && e.mat.emissive) {
          e.mat.emissive.copy(fromMats[i].emissive)
            .lerp(new THREE.Color(theme.palette[e.emissiveKey]), k);
          e.mat.emissiveIntensity = lerp(fromMats[i].intensity,
            (e.baseInt || 1) * theme.lights.bulbFactor, k);
        }
      });
      this._applyLights(theme, k, fromLights);
    };
    const swapTextures = () => {
      if (this.glassMat) this.glassMat.map = this._skyTexture(name).texture;
      if (this.rugMat) this.rugMat.map = this._rugTexture(name).texture;
      this._plants.forEach(({ g, base }) =>
        g.scale.setScalar(base * theme.plantScale));
      this._leafMeshes.forEach(({ mesh, keys }) => {
        keys.forEach((key, i) =>
          mesh.setColorAt(i, new THREE.Color(theme.palette[key])));
        if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
      });
      this._paintBoard(true);
      this.actors.forEach((a) => {
        if (a.roleData) this._paintScreens(a, a.roleData, 0);
      });
    };
    if (!this.motion || !this.active) {
      apply(1); swapTextures();
      this._themeAnim = null; this._pendingTexSwap = null;
    } else {
      this._themeAnim = { start: performance.now(), dur: 400, apply };
      this._pendingTexSwap = { at: performance.now() + 200, swap: swapTextures };
    }
    this.dirty = true;
  }

  _bindPointer() {
    const el = this.renderer.domElement;
    el.style.touchAction = "none";
    el.addEventListener("pointerdown", (ev) => {
      el.setPointerCapture(ev.pointerId);
      this.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      this._downAt = { x: ev.clientX, y: ev.clientY, t: performance.now() };
      this.lastInteract = performance.now();
      this._patrolCenter = null;
    });
    el.addEventListener("pointermove", (ev) => {
      if (!this.pointers.has(ev.pointerId)) { this._hover(ev); return; }
      const prev = this.pointers.get(ev.pointerId);
      if (this.pointers.size === 1) {
        this.targetAzimuth = clamp(
          this.targetAzimuth - (ev.clientX - prev.x) * 0.005, -0.75, 1.15);
        this.targetPolar = clamp(
          this.targetPolar - (ev.clientY - prev.y) * 0.004, 0.6, 1.22);
      } else if (this.pointers.size === 2) {
        const pts = Array.from(this.pointers.values());
        const before = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        this.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
        const pts2 = Array.from(this.pointers.values());
        const after = Math.hypot(pts2[0].x - pts2[1].x, pts2[0].y - pts2[1].y);
        if (before > 0) this._zoom(this.targetDistance * before / after);
        this.lastInteract = performance.now();
        this.dirty = true;
        return;
      }
      this.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      this.lastInteract = performance.now();
      this.dirty = true;
    });
    const end = (ev) => {
      const wasDown = this._downAt;
      this.pointers.delete(ev.pointerId);
      if (ev.type === "pointerup" && wasDown && this.pointers.size === 0 &&
          Math.hypot(ev.clientX - wasDown.x, ev.clientY - wasDown.y) < 6 &&
          performance.now() - wasDown.t < 450) {
        this._pick(ev); // 点击（非拖动）：选中工位推近 / 点空处复位
      }
      this._downAt = null;
    };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
    el.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      this._zoom(this.targetDistance + ev.deltaY * 0.012);
      this.lastInteract = performance.now();
      this._patrolCenter = null;
      this.dirty = true;
    }, { passive: false });
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") this._focus(null);
    });
  }
  _zoom(d) {
    this.targetDistance = clamp(d, 6, 26);
    if (!this.focusActor) this.userDistance = this.targetDistance;
  }
  _raycast(ev) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(
      ((ev.clientX - rect.left) / rect.width) * 2 - 1,
      -((ev.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(ndc, this.camera);
    const hits = ray.intersectObjects(this.actors.map((a) => a.hitProxy), false);
    return hits.length ? hits[0].object.userData.actor : null;
  }
  _hover(ev) {
    if (!this.enabled || !this.active) return;
    const now = performance.now();
    if (this._hoverAt && now - this._hoverAt < 90) return;
    this._hoverAt = now;
    this.renderer.domElement.style.cursor = this._raycast(ev) ? "pointer" : "";
  }
  _pick(ev) {
    this._focus(this._raycast(ev));
  }
  /* 选中工位镜头轻推近（app.js 无选中回调，纯内部视觉，不改外部状态） */
  _focus(actor) {
    this.focusActor = actor || null;
    this.lastInteract = performance.now();
    this._patrolCenter = null;
    if (actor) {
      if (this._azimuthBeforeFocus == null) {
        this._azimuthBeforeFocus = this.targetAzimuth;
      }
      this.targetDistance = clamp(this.baseDistance * 0.68, 6.2, 13);
      /* 轻转方位角朝向该工位（相对聚焦前角度，±0.16 内，不累积漂移） */
      const dx = actor.deskPos.x - this.baseTarget.x;
      this.targetAzimuth = clamp(this._azimuthBeforeFocus +
        clamp(dx * 0.045, -0.16, 0.16), -0.75, 1.15);
    } else {
      this.targetDistance = this.userDistance || this.baseDistance;
      if (this._azimuthBeforeFocus != null) {
        this.targetAzimuth = this._azimuthBeforeFocus;
        this._azimuthBeforeFocus = null;
      }
      this.targetAzimuth = clamp(this.targetAzimuth, -0.75, 1.15);
    }
    this.dirty = true;
  }

  resize() {
    const w = this.container.clientWidth || 800;
    const h = this.container.clientHeight || 480;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this._fitDistance();
    this.actors.forEach((a) => { a.chipW = 0; }); // 重新量气泡宽
    this.dirty = true;
  }
  _fitDistance() {
    if (!this._extent) return;
    const aspect = this.camera.aspect || 1.6;
    const fit = clamp(1.45 / aspect, 1, 1.55); // 窄窗自动拉远
    this.baseDistance = clamp(this._extent * fit, 8, 24);
    if (!this.focusActor && !this.userDistance) {
      this.targetDistance = this.baseDistance;
    }
  }
  setMotion(on) { this.motion = !!on; this.dirty = true; }
  setActive(on) { this.active = !!on; this.dirty = true; }
  setEnabled(on) {
    this.enabled = !!on;
    this.renderer.domElement.style.display = on ? "" : "none";
    this.labelLayer.style.display = on ? "" : "none";
    this.dirty = true;
  }

  setRoles(roles, lineName) {
    const prevStates = new Map(this.roles.map((r) => [String(r.role_id), r.state]));
    this.roles = roles || [];
    this.lineName = lineName || "";
    const sig = this.lineName + "|" + this.roles.map((r) =>
      [r.role_id, r.role, r.name, JSON.stringify(r.avatar || {})].join(":")).join(",");
    const rebuilt = sig !== this.signature;
    if (rebuilt) {
      this.signature = sig;
      this._buildRoom();
    }
    // 更新状态（不重建场景）
    const finishers = [], starters = [];
    this.roles.forEach((role, i) => {
      const actor = this.actors[i];
      if (!actor) return;
      actor.roleData = role;
      const prev = prevStates.get(String(role.role_id));
      if (!rebuilt && prev && prev !== role.state) {
        if (prev === "busy" && role.state === "celebrate") finishers.push(actor);
        if (prev === "queued" && role.state === "busy") starters.push(actor);
      }
      if (actor.state !== role.state || actor.label !== role.label) {
        actor.state = role.state; actor.label = role.label;
        this._paintScreens(actor, role, 0);
        actor.ringMat.color.setHex(STATE_COLORS[role.state] || 0x93a5ba);
        actor.ledMat.emissive.setHex(STATE_COLORS[role.state] || 0x93a5ba);
        this._applyFace(actor, role.state);
        actor.bang.visible = role.state === "attention" || role.state === "failed";
        actor.bang.material = role.state === "failed"
          ? actor.bangRedMat : actor.bangAmberMat;
        actor.zzz.visible = role.state === "offline";
        actor.sparkles.visible = role.state === "celebrate";
      }
      if (actor.chip) {
        actor.chipState.textContent = STATE_TEXT[role.state] || role.state;
        const label = role.label || "";
        actor.chipLabel.textContent = label;
        actor.chip.title = (role.name || "") +
          (label ? "：" + label : "");
        actor.chipLabel.style.display = label ? "" : "none";
        actor.chip.dataset.state = role.state;
        if (actor.chipProgress) {
          const segs = (role.progress && role.progress.segments) || [];
          actor.chipProgress.innerHTML = segs.map((seg) =>
            '<span class="chip-seg chip-seg-' + seg.state + '"></span>').join("");
          actor.chipProgress.style.display = segs.length ? "" : "none";
          actor.chip.title = role.progress
            ? role.progress.stage_label + "：" + (role.progress.current_action || "")
            : "";
        }
        actor.chipW = 0;
      }
    });
    /* 任务流转光点：5 秒窗口内先后出现「某岗 busy→celebrate 完成」与
       「另一岗 queued→busy 接手」（不要求同一轮轮询）才推导为交接；
       配对即消费，过期丢弃，推导不出事件就不假造。 */
    if (rebuilt) this._handoff = { finishers: [], starters: [] };
    if (this.motion) {
      const nowH = performance.now();
      finishers.forEach((a) => this._handoff.finishers.push({ actor: a, at: nowH }));
      starters.forEach((a) => this._handoff.starters.push({ actor: a, at: nowH }));
      const fresh = (e) => nowH - e.at <= 5000;
      this._handoff.finishers = this._handoff.finishers.filter(fresh);
      this._handoff.starters = this._handoff.starters.filter(fresh);
      this._handoff.starters = this._handoff.starters.filter((st) => {
        const fi = this._handoff.finishers.findIndex((f) => f.actor !== st.actor);
        if (fi < 0) return true;
        const from = this._handoff.finishers.splice(fi, 1)[0].actor;
        this._spawnPacket(from, st.actor);
        return false;
      });
    } else {
      this._handoff = { finishers: [], starters: [] };
    }
    this._paintBoard();
    this.dirty = true;
  }

  _spawnPacket(from, to) {
    const g = new THREE.Group();
    const paper = rbox(g, 0.3, 0.38, 0.03, 0.015, "paper", 0, 0, 0);
    paper.rotation.x = -0.5;
    box(g, 0.3, 0.07, 0.035, 0xd9a05f, 0, 0.12, 0.004);
    const glow = new THREE.Sprite(new THREE.SpriteMaterial({
      map: this.tex.glow.texture, color: this.palette.glow,
      transparent: true, opacity: 0.85, depthWrite: false }));
    glow.scale.setScalar(0.85);
    g.add(glow);
    const a = from.worldPos.clone(); a.y = 1.75;
    const b = to.worldPos.clone(); b.y = 1.75;
    g.position.copy(a);
    this.roomGroup.add(g);
    this.packets.push({ group: g, from: a, to: b,
      start: performance.now(), dur: 1300 });
  }

  _layout(n) {
    const colsTable = [1, 1, 2, 2, 2, 3, 3, 4, 4, 3, 4, 4, 4, 4, 4, 4, 4, 5, 5, 5, 5];
    const cols = colsTable[Math.min(n, 20)] || 5;
    const rows = Math.ceil(n / cols);
    return { cols, rows, sx: 2.95, sz: 3.05 };
  }

  _disposeRoom() {
    this.roomGroup.traverse((o) => {
      if (o.geometry && !o.geometry.userData.shared) o.geometry.dispose();
      if (o.material) {
        (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => {
          if (m.userData.shared) return;
          if (m.map) m.map.dispose();
          m.dispose();
        });
      }
    });
    this.scene.remove(this.roomGroup);
    this.roomGroup = new THREE.Group();
    this.scene.add(this.roomGroup);
    this.labelLayer.innerHTML = "";
    this.actors = [];
    this.packets = [];
    this.focusActor = null;
    this._azimuthBeforeFocus = null;
    this.board = null; this._boardSig = "";
  }

  _buildRoom() {
    this._disposeRoom();
    const n = Math.max(this.roles.length, 1);
    const { cols, rows, sx, sz } = this._layout(n);
    const empty = this.roles.length === 0;
    const roomW = empty ? 8.8 : Math.max(10.4, cols * sx + 4.6);
    const roomD = empty ? 7.4 : Math.max(8.8, rows * sz + 4.9);
    const backZ = -roomD / 2, leftX = -roomW / 2, rightX = roomW / 2;
    const deskOffX = 0.55, deskOffZ = 0.5;
    this._room = { roomW, roomD, backZ, leftX, rightX, cols, rows };
    this.baseTarget.set(empty ? 0 : deskOffX * 0.5, empty ? 1.0 : 0.85,
      empty ? -0.2 : deskOffZ * 0.4);
    this._extent = empty ? 7.6
      : 6.2 + Math.max(cols * sx, rows * sz * 1.25) * 0.72
        + (n <= 2 ? -0.8 : 0);
    if (empty && !this.focusActor) {
      this.targetAzimuth = 0.42; this.targetPolar = 1.0;
    }
    this._fitDistance();
    if (!this.userDistance) this.targetDistance = this.baseDistance;
    const sc = this.sun.shadow.camera;
    sc.left = -roomW / 2 - 3; sc.right = roomW / 2 + 3;
    sc.top = roomD / 2 + 4; sc.bottom = -roomD / 2 - 3;
    sc.near = 1; sc.far = 40;
    sc.updateProjectionMatrix();
    const shadowSize = n > 4 ? 1024 : 2048;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,
      n > 4 ? 1.25 : 1.6));
    if (this.sun.shadow.mapSize.x !== shadowSize) {
      this.sun.shadow.mapSize.set(shadowSize, shadowSize);
      if (this.sun.shadow.map) { this.sun.shadow.map.dispose(); this.sun.shadow.map = null; }
    }
    const G = this.roomGroup;

    /* 地面 diorama 底座 + 木地板 + 悬浮地面投影 */
    const ground = new THREE.Mesh(
      cachedGeo("groundDisc", () => new THREE.CircleGeometry(30, 40)),
      mat("ground", 1));
    ground.rotation.x = -Math.PI / 2;
    ground.position.y = -0.46;
    ground.receiveShadow = true;
    G.add(ground);
    rbox(G, roomW + 0.5, 0.42, roomD + 0.5, 0.12, "slab", 0, -0.22, 0, { recv: true });
    this.tex.wood.texture.repeat.set(roomW / 4.4, roomD / 4.4);
    this.floorMat = new THREE.MeshStandardMaterial({
      map: this.tex.wood.texture, roughness: 0.88,
      color: this.palette.floorTint });
    this.registerThemed(this.floorMat, { colorKey: "floorTint" });
    plane(G, roomW, roomD, this.floorMat, 0, 0.001, 0,
      { rx: -Math.PI / 2, recv: true });
    /* 地毯（圆角 + 图案纹理） */
    const rugW = cols * sx + 1.7, rugD = rows * sz + 1.9;
    const rugShape = new THREE.Shape();
    const rw = rugW / 2, rd = rugD / 2, rr = 0.35;
    rugShape.moveTo(-rw + rr, -rd);
    rugShape.lineTo(rw - rr, -rd); rugShape.quadraticCurveTo(rw, -rd, rw, -rd + rr);
    rugShape.lineTo(rw, rd - rr); rugShape.quadraticCurveTo(rw, rd, rw - rr, rd);
    rugShape.lineTo(-rw + rr, rd); rugShape.quadraticCurveTo(-rw, rd, -rw, rd - rr);
    rugShape.lineTo(-rw, -rd + rr); rugShape.quadraticCurveTo(-rw, -rd, -rw + rr, -rd);
    const rugGeo = new THREE.ShapeGeometry(rugShape, 8);
    { // ShapeGeometry 的 UV 是原始坐标，归一化到 0..1 贴图案
      const uv = rugGeo.attributes.uv, pos = rugGeo.attributes.position;
      for (let i = 0; i < uv.count; i++) {
        uv.setXY(i, (pos.getX(i) + rw) / rugW, (pos.getY(i) + rd) / rugD);
      }
    }
    this.rugMat = new THREE.MeshStandardMaterial({
      map: this._rugTexture(this.theme).texture, roughness: 0.96 });
    const rug = new THREE.Mesh(rugGeo, this.rugMat);
    rug.rotation.x = -Math.PI / 2;
    rug.position.set(deskOffX, 0.02, deskOffZ + 0.15);
    rug.receiveShadow = true;
    G.add(rug);

    /* 后墙：左侧实墙（白板区）+ 右侧整面落地窗（暮色城市） */
    const wallH = 4.35;
    const solidW = Math.min(3.7, roomW * 0.34);
    box(G, solidW, wallH, 0.18, "wall", leftX + solidW / 2, wallH / 2, backZ, { recv: true });
    box(G, solidW, 1.05, 0.05, "wainscot", leftX + solidW / 2, 0.53, backZ + 0.1);
    box(G, solidW, 0.09, 0.06, "skirt", leftX + solidW / 2, 0.045, backZ + 0.11);
    box(G, solidW, 0.07, 0.24, "trim", leftX + solidW / 2, wallH - 0.02, backZ);
    const winX0 = leftX + solidW, winX1 = rightX - 0.15;
    const winW = winX1 - winX0, winCx = (winX0 + winX1) / 2;
    this.glassMat = new THREE.MeshBasicMaterial({
      map: this._skyTexture(this.theme).texture, fog: false });
    this.glassMat.toneMapped = false;
    plane(G, winW, wallH - 0.55, this.glassMat,
      winCx, (wallH - 0.55) / 2 + 0.42, backZ - 0.04);
    box(G, winW + 0.1, 0.42, 0.2, "wainscot", winCx, 0.21, backZ, { recv: true }); // 窗下墙
    box(G, winW + 0.16, 0.09, 0.3, "woodDark", winCx, 0.46, backZ + 0.04); // 窗台
    box(G, winW + 0.1, 0.16, 0.22, "trim", winCx, wallH - 0.08, backZ); // 窗顶框
    const mullions = Math.max(3, Math.round(winW / 1.55));
    for (let i = 0; i <= mullions; i++) {
      box(G, 0.07, wallH - 0.55, 0.09, "trim",
        winX0 + (winW * i) / mullions, (wallH - 0.55) / 2 + 0.42, backZ + 0.02);
    }
    box(G, winW, 0.06, 0.09, "trim", winCx, 2.85, backZ + 0.02);
    /* 窗台小盆栽 + 书 */
    this._plant(G, winX0 + 0.55, 0.5, backZ + 0.1, 0.42);
    box(G, 0.3, 0.05, 0.22, 0x8a5f4d, winX1 - 0.7, 0.53, backZ + 0.08, { ry: 0.2 });
    box(G, 0.26, 0.045, 0.2, 0x5f7386, winX1 - 0.7, 0.58, backZ + 0.08, { ry: -0.12 });
    /* 窗顶串灯（暖色小点，暮色氛围） */
    const stringN = Math.floor(winW / 0.42);
    const bulbItems = [];
    for (let i = 0; i <= stringN; i++) {
      const fx = i / stringN;
      const sag = Math.sin(fx * Math.PI * Math.max(2, mullions)) * 0.09;
      bulbItems.push({ p: [winX0 + 0.15 + fx * (winW - 0.3),
        wallH - 0.34 - Math.abs(sag), backZ + 0.22] });
    }
    instanced(G, cachedGeo("sp0.032", () => new THREE.SphereGeometry(0.032, 10, 8)),
      emissiveMat("warmGlow", 1.9), bulbItems);

    /* 左墙（diorama 第二面墙）：墙裙 + 踢脚 + 挂画 + 时钟 + 浮层架 */
    box(G, 0.18, wallH, roomD, "wallSide", leftX, wallH / 2, 0, { recv: true });
    box(G, 0.05, 1.05, roomD, "wainscot", leftX + 0.1, 0.53, 0);
    box(G, 0.06, 0.09, roomD, "skirt", leftX + 0.11, 0.045, 0);
    box(G, 0.24, 0.07, roomD, "trim", leftX, wallH - 0.02, 0);
    [[0.1, this.tex.poster0], [1.55, this.tex.poster1]].forEach(([pz, tex]) => {
      box(G, 0.05, 1.06, 0.86, "walnut", leftX + 0.13, 2.72, pz);
      plane(G, 0.74, 0.94, cachedMat("poster" + pz, () =>
        new THREE.MeshStandardMaterial({ map: tex.texture, roughness: 0.9 })),
        leftX + 0.165, 2.72, pz, { ry: Math.PI / 2 });
    });
    this._clock(G, leftX + 0.16, 3.35, -1.7);
    /* 浮层架：书 + 小植 + 陶罐 */
    box(G, 0.34, 0.05, 1.7, "woodDark", leftX + 0.28, 2.05, -2.9);
    const shelfBookCols = [0x8a5f4d, 0x5f7386, 0x7d8b74, 0xa8895a, 0x6e5a72, 0x9a6a5a];
    shelfBookCols.forEach((c, i) => {
      const bh = 0.34 + (i % 3) * 0.05;
      box(G, 0.2, bh, 0.07, c, leftX + 0.28, 2.08 + bh / 2, -3.5 + i * 0.1,
        { rz: i === 5 ? 0.16 : 0 });
    });
    this._plant(G, leftX + 0.28, 2.08, -2.35, 0.34);
    cyl(G, 0.09, 0.12, 0.26, "terracotta", leftX + 0.28, 2.21, -2.62);

    /* 白板：显示真实线名与岗位状态（canvas 重绘） */
    this.board = canvasTexture(1024, 560, () => {});
    const boardCx = leftX + solidW / 2;
    rbox(G, solidW - 0.42, 1.86, 0.07, 0.03, "walnut", boardCx, 2.32, backZ + 0.14,
      { cast: true });
    plane(G, solidW - 0.58, 1.7,
      new THREE.MeshStandardMaterial({ map: this.board.texture, roughness: 0.45 }),
      boardCx, 2.32, backZ + 0.185);
    box(G, solidW - 0.7, 0.045, 0.12, "metalLight", boardCx, 1.36, backZ + 0.2);
    cyl(G, 0.018, 0.018, 0.16, 0xd95f57, boardCx - 0.5, 1.4, backZ + 0.2, { rz: Math.PI / 2 });
    cyl(G, 0.018, 0.018, 0.16, 0x3c4658, boardCx - 0.28, 1.4, backZ + 0.2, { rz: Math.PI / 2 });

    this._bookshelf(G, rightX - 1.0, backZ + 0.42);
    this._sofaArea(G, leftX, roomD);
    this._plant(G, rightX - 0.75, 0, roomD / 2 - 0.95, 1.15);
    this._plant(G, leftX + 0.72, 0, backZ + 0.85, 0.95);
    this._pendants(G, cols, deskOffX, deskOffZ, rows, sz);

    /* 工位 + 形象（动态数量，末行居中） */
    this.roles.forEach((role, i) => {
      const row = Math.floor(i / cols);
      const inRow = Math.min(cols, this.roles.length - row * cols);
      const col = i - row * cols;
      const x = deskOffX + (col - (inRow - 1) / 2) * sx;
      const z = deskOffZ + (row - (rows - 1) / 2) * sz;
      const actor = this._buildDesk(role, i, x, z);
      this.actors.push(actor);
      G.add(actor.group);
      const chip = document.createElement("div");
      chip.className = "office-chip";
      chip.dataset.state = role.state || "idle";
      chip.innerHTML = '<div class="chip-head"><span class="chip-dot"></span>' +
        '<span class="chip-name"></span><span class="chip-state"></span></div>' +
        '<div class="chip-label"></div><div class="chip-progress"></div>';
      chip.querySelector(".chip-name").textContent = role.name || role.role || "岗位";
      chip.style.setProperty("--chip-color", resolveLook(role).color);
      this.labelLayer.appendChild(chip);
      actor.chip = chip;
      actor.chipState = chip.querySelector(".chip-state");
      actor.chipLabel = chip.querySelector(".chip-label");
      actor.chipProgress = chip.querySelector(".chip-progress");
      actor.chipState.textContent = STATE_TEXT[role.state] || "";
      actor.chipLabel.textContent = role.label || "";
      chip.title = (role.name || "") +
        (role.label ? "：" + role.label : "");
      actor.chipLabel.style.display = role.label ? "" : "none";
      actor.state = role.state; actor.label = role.label;
      actor.roleData = role;
      this._paintScreens(actor, role, 0);
      this._applyFace(actor, role.state);
      actor.bang.visible = role.state === "attention" || role.state === "failed";
      actor.bang.material = role.state === "failed"
        ? actor.bangRedMat : actor.bangAmberMat;
      actor.zzz.visible = role.state === "offline";
      actor.sparkles.visible = role.state === "celebrate";
    });
    if (!this.roles.length) {
      const chip = document.createElement("div");
      chip.className = "office-chip office-chip-empty";
      chip.textContent = "当前线还没有岗位：到「岗位卡」制定岗位，或新建线时填业务内容自动生成，这里就会出现对应工位";
      this.labelLayer.appendChild(chip);
    }
    this._paintBoard();
    this.dirty = true;
  }

  _clock(parent, x, y, z) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    g.rotation.y = Math.PI / 2;
    parent.add(g);
    cyl(g, 0.36, 0.36, 0.06, "walnut", 0, 0, 0, { rx: Math.PI / 2 });
    const face = canvasTexture(256, 256, (ctx) => {
      ctx.fillStyle = "#f2ead8";
      ctx.beginPath(); ctx.arc(128, 128, 124, 0, 7); ctx.fill();
      for (let i = 0; i < 12; i++) {
        const a = (i / 12) * Math.PI * 2;
        ctx.fillStyle = i % 3 === 0 ? "#3c4658" : "#9aa5b5";
        ctx.save();
        ctx.translate(128 + Math.sin(a) * 102, 128 - Math.cos(a) * 102);
        ctx.rotate(a);
        ctx.fillRect(-3, -11, 6, i % 3 === 0 ? 22 : 13);
        ctx.restore();
      }
    });
    const faceMesh = new THREE.Mesh(
      cachedGeo("clockFace", () => new THREE.CircleGeometry(0.33, 36)),
      new THREE.MeshStandardMaterial({ map: face.texture, roughness: 0.6 }));
    faceMesh.position.z = 0.035;
    g.add(faceMesh);
    const hour = new THREE.Group(); hour.position.z = 0.05; g.add(hour);
    box(hour, 0.035, 0.19, 0.012, 0x2c3850, 0, 0.07, 0);
    const minute = new THREE.Group(); minute.position.z = 0.058; g.add(minute);
    box(minute, 0.026, 0.28, 0.012, 0x2c3850, 0, 0.11, 0);
    const second = new THREE.Group(); second.position.z = 0.066; g.add(second);
    box(second, 0.012, 0.3, 0.008, 0xc96a55, 0, 0.1, 0);
    sph(g, 0.028, 0xc96a55, 0, 0, 0.07);
    this.clockHands = { hour, minute, second };
  }

  _plant(parent, x, y, z, scale) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    g.scale.setScalar((scale || 1) * THEMES[this.theme].plantScale);
    parent.add(g);
    this._plants.push({ g, base: scale || 1 });
    cyl(g, 0.24, 0.17, 0.42, "terracotta", 0, 0.21, 0, { cast: true });
    cyl(g, 0.255, 0.255, 0.07, "terracottaDark", 0, 0.42, 0);
    cyl(g, 0.21, 0.21, 0.03, 0x4a3826, 0, 0.45, 0);
    cyl(g, 0.028, 0.04, 0.55, 0x5b4632, 0, 0.68, 0);
    const leafCols = ["leafA", "leafB", "leafC"];
    const rnd = mulberry((x * 1000 + z * 777) | 0);
    const items = [], keys = [];
    for (let layer = 0; layer < 3; layer++) {
      const count = 7 - layer;
      for (let i = 0; i < count; i++) {
        const a = (i / count) * Math.PI * 2 + layer * 0.7 + rnd() * 0.4;
        const key = leafCols[(i + layer) % 3];
        keys.push(key);
        items.push({ p: [Math.cos(a) * 0.07, 0.82 + layer * 0.2,
            Math.sin(a) * 0.07],
          r: [0.85 - layer * 0.24, -a + Math.PI / 2, 0], order: "YXZ",
          s: 1.25 - layer * 0.22, color: this.palette[key] });
      }
    }
    const leafMesh = instanced(g, leafGeo(),
      cachedMat("leafInstanced", () => new THREE.MeshStandardMaterial({
        color: 0xffffff, roughness: 0.9, side: THREE.DoubleSide })),
      items, true);
    this._leafMeshes.push({ mesh: leafMesh, keys });
    return g;
  }

  _bookshelf(parent, x, z) {
    const g = new THREE.Group();
    g.position.set(x, 0, z);
    parent.add(g);
    const W = 1.75, H = 2.62, D = 0.4;
    box(g, 0.07, H, D, "walnut", -W / 2, H / 2, 0, { cast: true });
    box(g, 0.07, H, D, "walnut", W / 2, H / 2, 0, { cast: true });
    box(g, W + 0.07, 0.08, D + 0.04, "walnut", 0, H, 0, { cast: true });
    box(g, W, H, 0.04, "walnutDark", 0, H / 2, -D / 2 + 0.02);
    const bookCols = [0x8a5f4d, 0x5f7386, 0x7d8b74, 0xa8895a, 0x6e5a72,
      0x9a6a5a, 0x54627a, 0xb59a6e, 0x707a5a];
    const rnd = mulberry(4242);
    const bookItems = [];
    for (let shelf = 0; shelf < 4; shelf++) {
      const sy = 0.14 + shelf * 0.62;
      box(g, W, 0.05, D, "woodDark", 0, sy, 0);
      let bx = -W / 2 + 0.12;
      while (bx < W / 2 - 0.24) {
        if (rnd() > 0.86) { // 横放书摞
          const sw = 0.3;
          for (let s = 0; s < 3; s++) {
            bookItems.push({ p: [bx + sw / 2, sy + 0.055 + s * 0.057, 0.02],
              r: [0, (rnd() - 0.5) * 0.14, 0], s: [sw, 0.055, 0.24],
              color: bookCols[(rnd() * 9) | 0] });
          }
          bx += sw + 0.1;
          continue;
        }
        const bw = 0.055 + rnd() * 0.045;
        const bh = 0.36 + rnd() * 0.15;
        bookItems.push({ p: [bx + bw / 2, sy + 0.025 + bh / 2, 0.02],
          r: [0, 0, rnd() > 0.93 ? 0.13 : 0], s: [bw, bh, 0.25],
          color: bookCols[(rnd() * 9) | 0] });
        bx += bw + 0.008;
      }
    }
    instanced(g, UNIT_BOX(), INSTANCED_MAT(), bookItems);
    this._plant(g, -0.55, H + 0.04, 0, 0.5);
    cyl(g, 0.1, 0.13, 0.3, 0x8a9a8d, 0.5, H + 0.19, 0); // 陶瓶
  }

  _sofaArea(parent, leftX, roomD) {
    const g = new THREE.Group();
    parent.add(g);
    const cx = leftX + 0.8, cz = 0.95;
    /* 圆地毯 */
    const roundRug = new THREE.Mesh(
      cachedGeo("roundRug", () => new THREE.CircleGeometry(1.55, 36)),
      mat(0x5a5a52, 0.97));
    roundRug.rotation.x = -Math.PI / 2;
    roundRug.position.set(cx + 0.75, 0.015, cz);
    roundRug.receiveShadow = true;
    g.add(roundRug);
    const ringLine = torus(g, 1.38, 0.016, 0xa8895a, cx + 0.75, 0.025, cz,
      { rx: Math.PI / 2 });
    ringLine.scale.z = 0.4;
    /* 沙发（朝向室内 +x）：底座/靠背/扶手/坐垫/抱枕 */
    const sofa = new THREE.Group();
    sofa.position.set(cx, 0, cz);
    sofa.rotation.y = Math.PI / 2;
    g.add(sofa);
    rbox(sofa, 2.5, 0.42, 0.95, 0.1, "sage", 0, 0.36, 0, { cast: true, recv: true });
    rbox(sofa, 2.5, 0.85, 0.24, 0.1, "sageDark", 0, 0.82, -0.38,
      { cast: true, rx: -0.08 });
    [-1, 1].forEach((s) => {
      rbox(sofa, 0.26, 0.34, 0.95, 0.1, "sageDark", s * 1.14, 0.72, 0,
        { cast: true });
      cyl(sofa, 0.03, 0.024, 0.16, "woodDark", s * 1.08, 0.08, 0.36);
      cyl(sofa, 0.03, 0.024, 0.16, "woodDark", s * 1.08, 0.08, -0.36);
    });
    [-0.56, 0.56].forEach((px, i) => {
      rbox(sofa, 1.04, 0.2, 0.78, 0.08, "sageLight", px, 0.62, 0.05,
        { cast: true });
      rbox(sofa, 1.0, 0.55, 0.18, 0.08, "sageLight", px, 0.92, -0.24,
        { rx: -0.14 });
      const pillow = rbox(sofa, 0.42, 0.42, 0.14, 0.09,
        i ? 0xc08a5a : "cream", px + (i ? 0.28 : -0.28), 0.86, -0.1,
        { rz: i ? -0.18 : 0.15, rx: -0.2 });
      
    });
    /* 茶几 + 杯子 + 书 + 小植 */
    const tableX = cx + 1.25;
    cyl(g, 0.52, 0.52, 0.05, "wood", tableX, 0.44, cz, { cast: true, recv: true });
    cyl(g, 0.04, 0.04, 0.42, "metal", tableX, 0.21, cz);
    cyl(g, 0.3, 0.34, 0.04, "metal", tableX, 0.02, cz);
    cyl(g, 0.055, 0.045, 0.11, "cream", tableX - 0.2, 0.52, cz + 0.18);
    box(g, 0.34, 0.045, 0.25, 0x8a5f4d, tableX + 0.12, 0.49, cz - 0.14, { ry: 0.4 });
    box(g, 0.3, 0.04, 0.22, "paper", tableX + 0.12, 0.53, cz - 0.14, { ry: 0.32 });
    this._plant(g, tableX + 0.05, 0.47, cz + 0.28, 0.34);
    /* 落地灯（暖光源） */
    const lampX = leftX + 0.62, lampZ = cz - 1.85;
    cyl(g, 0.2, 0.24, 0.05, "metal", lampX, 0.025, lampZ);
    cyl(g, 0.022, 0.022, 1.55, "metal", lampX, 0.8, lampZ);
    const shadeMesh = cyl(g, 0.19, 0.26, 0.34, 0xe9d9bc, lampX, 1.68, lampZ,
      { cast: true });
    shadeMesh.material = new THREE.MeshStandardMaterial({
      color: this.palette.cream, roughness: 0.9,
      emissive: this.palette.warmGlow, emissiveIntensity: 0.55,
      side: THREE.DoubleSide });
    this.registerThemed(shadeMesh.material,
      { colorKey: "cream", emissiveKey: "warmGlow", baseInt: 0.55 });
    sph(g, 0.07, 0, lampX, 1.6, lampZ, { material: emissiveMat("warmGlow", 2.2) });
    this.lampLight.position.set(lampX + 0.25, 1.62, lampZ);
    /* 前左角小边柜 + 唱片机感摆件（克制） */
    const cabZ = roomD / 2 - 0.85;
    rbox(g, 0.62, 0.62, 1.5, 0.04, "walnut", leftX + 0.48, 0.36, cabZ, { cast: true });
    box(g, 0.04, 0.44, 0.62, "walnutLight", leftX + 0.8, 0.36, cabZ - 0.36);
    box(g, 0.04, 0.44, 0.62, "walnutLight", leftX + 0.8, 0.36, cabZ + 0.36);
    cyl(g, 0.3, 0.3, 0.035, 0x2c2c34, leftX + 0.48, 0.7, cabZ - 0.3);
    cyl(g, 0.09, 0.09, 0.04, 0xc08a5a, leftX + 0.48, 0.705, cabZ - 0.3);
    this._plant(g, leftX + 0.48, 0.67, cabZ + 0.42, 0.55);
  }

  _pendants(parent, cols, offX, offZ, rows, sz) {
    /* 两盏对称吊灯 x=±roomW×0.22、z=0.4，随房间宽度外移覆盖外侧工位，
       灯具与真实光源一一对齐，不做假灯 */
    const bulbMat = emissiveMat("warmGlow", 2.4);
    const glowMat = new THREE.SpriteMaterial({ map: this.tex.glow.texture,
      color: this.palette.glow, transparent: true, opacity: 0.5,
      depthWrite: false });
    this.registerThemed(glowMat, { colorKey: "glow" });
    const pendantX = (this._room ? this._room.roomW : 10.4) * 0.22;
    [-pendantX, pendantX].forEach((x, i) => {
      const z = 0.4;
      /* 线缆上端截到墙高 y=4.35 并收进吸顶盘，不再浮空穿出墙顶 */
      cyl(parent, 0.014, 0.014, 0.87, "trim", x, 3.915, z);
      cyl(parent, 0.06, 0.075, 0.035, "trim", x, 4.332, z);
      cyl(parent, 0.07, 0.3, 0.32, 0x35425a, x, 3.32, z, { cast: true });
      cyl(parent, 0.26, 0.28, 0.04, 0xd9a05f, x, 3.18, z);
      sph(parent, 0.085, 0, x, 3.13, z, { material: bulbMat });
      const glow = new THREE.Sprite(glowMat);
      glow.scale.setScalar(1.5);
      glow.position.set(x, 3.12, z);
      parent.add(glow);
      this.pendantLights[i].position.set(x, 3.05, z);
    });
  }

  /* ================= 工位 + 角色 ================= */
  _buildDesk(role, index, x, z) {
    const look = resolveLook(role);
    const group = new THREE.Group();
    group.position.set(x, 0, z);
    const soft = look.soft, softDark = shade(soft, 0.78), softLight = shade(soft, 1.18);
    const stateColor = STATE_COLORS[role.state] || 0x93a5ba;

    /* 状态光晕：柔光圆盘 + 细环（克制，不抢戏） */
    const ringMat = new THREE.MeshBasicMaterial({
      map: this.tex.glow.texture, color: stateColor, transparent: true,
      opacity: 0.4, depthWrite: false });
    const glowDisc = plane(group, 2.9, 2.9, ringMat, 0, 0.035, 0.05,
      { rx: -Math.PI / 2 });
    glowDisc.scale.y = 0.82;
    const ringLineMat = new THREE.MeshBasicMaterial({ color: stateColor,
      transparent: true, opacity: 0.55, depthWrite: false });
    const ring = torus(group, 1.18, 0.014, 0, 0, 0.04, 0.05,
      { rx: Math.PI / 2, material: ringLineMat });
    ring.scale.set(1, 0.82, 0.5);

    /* 桌子：哑光暖木桌面 + 深色桌边 + 金属腿 + 线缆槽 */
    rbox(group, 2.15, 0.09, 0.98, 0.035, "deskTop", 0, 0.78, 0.3,
      { cast: true, recv: true });
    box(group, 2.05, 0.05, 0.88, "deskEdge", 0, 0.72, 0.3);
    [[-0.98, -0.05], [0.98, -0.05], [-0.98, 0.65], [0.98, 0.65]].forEach(([lx, lz]) =>
      cyl(group, 0.032, 0.026, 0.72, "metal", lx, 0.36, lz, { cast: true }));
    box(group, 1.7, 0.09, 0.16, "metal", 0, 0.62, -0.02); // 线缆槽
    /* 桌垫 + 键盘（键帽纹理）+ 鼠标 */
    rbox(group, 1.15, 0.018, 0.46, 0.008, 0x3a4658, -0.05, 0.835, 0.36,
      { recv: true });
    const kbGroup = new THREE.Group(); // 制作/审查岗需把键盘后移给道具让位
    group.add(kbGroup);
    rbox(kbGroup, 0.78, 0.035, 0.27, 0.015, 0x2b3342, -0.15, 0.855, 0.36);
    plane(kbGroup, 0.74, 0.235,
      cachedMat("kbTop", () => new THREE.MeshStandardMaterial({
        map: this.tex.keyboard.texture, roughness: 0.8 })),
      -0.15, 0.874, 0.36, { rx: -Math.PI / 2 });
    box(kbGroup, 0.07, 0.012, 0.05, 0x9fb4c8, 0.17, 0.876, 0.28);
    const mouseMesh = sph(group, 0.052, 0x2b3342, 0.38, 0.855, 0.38,
      { sx: 1, sy: 0.55, sz: 1.45 });
    /* 桌下主机 + 状态灯带 */
    rbox(group, 0.34, 0.62, 0.72, 0.03, 0x2c3444, 0.82, 0.33, 0.28, { cast: true });
    const ledMat = new THREE.MeshStandardMaterial({ color: 0x1a2028,
      emissive: stateColor, emissiveIntensity: 1.6, roughness: 0.5 });
    box(group, 0.02, 0.5, 0.03, 0, 0.66, 0.33, 0.6, { material: ledMat });
    cyl(group, 0.09, 0.09, 0.02, 0x1a2028, 0.645, 0.42, 0.3, { rz: Math.PI / 2 });
    cyl(group, 0.09, 0.09, 0.02, 0x1a2028, 0.645, 0.2, 0.3, { rz: Math.PI / 2 });

    /* 双屏：主屏显示真实状态内容，副屏图表；屏幕辉光随主题微调 */
    const monitor = canvasTexture(384, 240, () => {});
    const monitor2 = canvasTexture(320, 240, () => {});
    const screenMat = new THREE.MeshBasicMaterial({ map: monitor.texture });
    screenMat.color.setHex(this.palette.screenTint);
    this.registerThemed(screenMat, { colorKey: "screenTint" });
    const screen2Mat = new THREE.MeshBasicMaterial({ map: monitor2.texture });
    screen2Mat.color.setHex(this.palette.screenTint);
    this.registerThemed(screen2Mat, { colorKey: "screenTint" });
    const makeMonitor = (w, h, matScreen, px, pz, ry) => {
      const mg = new THREE.Group();
      mg.position.set(px, 0.825, pz);
      mg.rotation.y = ry;
      group.add(mg);
      rbox(mg, 0.34, 0.035, 0.24, 0.015, "metal", 0, 0.02, 0.02);
      box(mg, 0.09, 0.26, 0.05, "metal", 0, 0.15, -0.04);
      rbox(mg, w, h, 0.045, 0.02, 0x1c2733, 0, 0.17 + h / 2, 0,
        { cast: true });
      plane(mg, w - 0.07, h - 0.07, matScreen, 0, 0.17 + h / 2, 0.026);
      box(mg, w * 0.3, 0.018, 0.01, "metalLight", 0, 0.182, 0.028);
      return mg;
    };
    makeMonitor(0.94, 0.58, screenMat, 0.3, 0.02, -0.34);
    makeMonitor(0.68, 0.5, screen2Mat, 0.82, 0.22, -0.78);

    /* 台灯：暖光小光源（发光罩 + 桌面光池，不占真实光源数） */
    cyl(group, 0.09, 0.11, 0.035, "metal", -0.9, 0.845, 0.02);
    const lampArm = cyl(group, 0.016, 0.016, 0.52, "metal", -0.84, 1.08, 0.02);
    lampArm.rotation.z = -0.32;
    const lampShade = cyl(group, 0.055, 0.13, 0.17, "cream", -0.68, 1.32, 0.06,
      { cast: true });
    lampShade.rotation.z = 0.55;
    sph(group, 0.045, 0, -0.63, 1.27, 0.08,
      { material: emissiveMat("warmGlow", 2.0) });
    const poolMat = new THREE.MeshBasicMaterial({ map: this.tex.glow.texture,
      color: this.palette.glow, transparent: true, opacity: 0.32,
      depthWrite: false });
    this.registerThemed(poolMat, { colorKey: "glow" });
    plane(group, 0.85, 0.85, poolMat, -0.55, 0.832, 0.22, { rx: -Math.PI / 2 });

    /* 杯子 + 文件架 + 笔筒 + 小盆栽 */
    cyl(group, 0.055, 0.046, 0.13, "cream", -0.62, 0.89, 0.52);
    torus(group, 0.04, 0.011, "cream", -0.565, 0.89, 0.52, { arc: Math.PI, rz: -Math.PI / 2 });
    cyl(group, 0.048, 0.048, 0.012, 0x6b4a30, -0.62, 0.95, 0.52);
    const tray = new THREE.Group();
    tray.position.set(-0.88, 0.825, 0.55);
    tray.rotation.y = 0.14;
    group.add(tray);
    box(tray, 0.34, 0.02, 0.26, "metalLight", 0, 0.01, 0);
    box(tray, 0.34, 0.02, 0.26, "metalLight", 0, 0.13, 0);
    [-0.16, 0.16].forEach((tx) => box(tray, 0.02, 0.14, 0.26, "metalLight", tx, 0.07, 0));
    box(tray, 0.28, 0.035, 0.21, "paper", 0, 0.04, 0, { ry: 0.06 });
    box(tray, 0.28, 0.03, 0.21, 0xd8cfbc, 0, 0.155, 0, { ry: -0.08 });
    cyl(group, 0.05, 0.045, 0.12, "terracotta", -0.97, 0.885, 0.3);
    [0xd9a05f, 0x5f7386, 0x8a9aab].forEach((c, i) => {
      const pen = cyl(group, 0.009, 0.009, 0.2, c, -0.985 + i * 0.018, 0.99, 0.295 + i * 0.008);
      pen.rotation.z = -0.18 + i * 0.14;
    });

    /* 椅子：坐垫/靠背圆角 + 扶手 + 气杆 + 五星脚 */
    const chair = new THREE.Group();
    chair.position.set(-0.22, 0, -0.36);
    group.add(chair);
    rbox(chair, 0.64, 0.13, 0.6, 0.055, "fabric", 0, 0.52, 0,
      { cast: true, recv: true });
    const back = rbox(chair, 0.6, 0.78, 0.12, 0.055, "fabric", 0, 1.0, -0.32,
      { cast: true });
    back.rotation.x = 0.1;
    rbox(chair, 0.34, 0.3, 0.07, 0.03, soft, 0, 0.82, -0.24, { rx: 0.1 }); // 唯一道具岗位色：腰枕
    [-1, 1].forEach((s) => {
      cyl(chair, 0.022, 0.022, 0.2, "metal", s * 0.34, 0.66, -0.02);
      rbox(chair, 0.09, 0.045, 0.42, 0.02, "metal", s * 0.34, 0.78, 0.0);
    });
    cyl(chair, 0.035, 0.035, 0.42, "metalLight", 0, 0.27, -0.04,
      { metal: 0.55, rough: 0.4 });
    const spokes = [], casters = [];
    for (let i = 0; i < 5; i++) {
      const a = (i / 5) * Math.PI * 2 + 0.4;
      spokes.push({ p: [Math.cos(a) * 0.2, 0.06, -0.04 + Math.sin(a) * 0.2],
        r: [0, -a, 0], s: [0.38, 0.035, 0.06], color: this.palette.metal });
      casters.push({ p: [Math.cos(a) * 0.38, 0.045, -0.04 + Math.sin(a) * 0.38],
        color: 0x222a38 });
    }
    instanced(chair, UNIT_BOX(), INSTANCED_MAT(), spokes);
    instanced(chair, cachedGeo("sp0.045", () =>
      new THREE.SphereGeometry(0.045, 12, 9)), INSTANCED_MAT(), casters);

    const actor = this._buildPerson(group, role, look, soft, softDark, softLight);
    Object.assign(actor, {
      group, monitor, monitor2, keyboardGroup: kbGroup, mouseMesh, ringMat: ringLineMat, glowMat: ringMat,
      ledMat, look, kind: busyKind(role, look.style),
      state: role.state, label: role.label, phase: index * 1.37 + look.seed % 7,
      chip: null, chipW: 0, roleData: role, lastScreen: -9,
      worldPos: new THREE.Vector3(x - 0.22, 2.04, z - 0.18),
      deskPos: new THREE.Vector3(x, 0.9, z + 0.1),
      pose: null, nextBlink: 1 + (look.seed % 30) / 10, blinkUntil: 0,
    });
    /* 点击拾取代理（不可见盒） */
    const hit = new THREE.Mesh(UNIT_BOX(), new THREE.MeshBasicMaterial({
      transparent: true, opacity: 0, depthWrite: false, colorWrite: false }));
    hit.scale.set(2.3, 2.0, 1.9);
    hit.position.set(0, 1.0, 0);
    hit.userData.actor = actor;
    hit.visible = false;
    group.add(hit);
    actor.hitProxy = hit;

    /* 状态小图标：提醒/失败感叹号、离线 Z、庆祝星屑（小而克制） */
    const mkSprite = (tex, scale) => {
      const sp = new THREE.Sprite(new THREE.SpriteMaterial({
        map: tex.texture, transparent: true, depthWrite: false }));
      sp.scale.setScalar(scale);
      sp.position.set(0.2, 1.96, -0.18);
      sp.visible = false;
      group.add(sp);
      return sp;
    };
    actor.bangAmberMat = new THREE.SpriteMaterial({
      map: this.tex.bangAmber.texture, transparent: true, depthWrite: false });
    actor.bangRedMat = new THREE.SpriteMaterial({
      map: this.tex.bangRed.texture, transparent: true, depthWrite: false });
    actor.bang = mkSprite(this.tex.bangAmber, 0.34);
    actor.zzz = mkSprite(this.tex.zzz, 0.3);
    const sparkles = new THREE.Group();
    sparkles.position.set(-0.22, 1.85, -0.18);
    sparkles.visible = false;
    group.add(sparkles);
    actor.sparkleSprites = [];
    for (let i = 0; i < 6; i++) {
      const sp = new THREE.Sprite(new THREE.SpriteMaterial({
        map: this.tex.star.texture, transparent: true, depthWrite: false,
        opacity: 0.9 }));
      sp.scale.setScalar(0.16);
      sparkles.add(sp);
      actor.sparkleSprites.push(sp);
    }
    actor.sparkles = sparkles;
    this._addProps(group, role, look, soft, actor);
    return actor;
  }

  /* 角色：大头小身圆润比例（头:身≈1:1.2），服装分层，面部随状态 */
  _buildPerson(group, role, look, soft, softDark, softLight) {
    const person = new THREE.Group();
    person.position.set(-0.22, 0.58, -0.22);
    group.add(person);
    const body = new THREE.Group();
    person.add(body);
    /* 躯干：外套胶囊 + 内搭领口 + 纽扣 + 下摆 */
    const torso = capsule(body, 0.215, 0.3, soft, 0, 0.34, 0, { cast: true });
    torso.scale.set(1.08, 1, 0.88);
    sph(body, 0.2, soft, 0, 0.56, 0, { sx: 1.18, sy: 0.68, sz: 0.92, cast: true });
    const inner = sph(body, 0.13, "cream", 0, 0.47, 0.13,
      { sx: 0.78, sy: 1.25, sz: 0.55 });
    inner.rotation.x = 0.18;
    [-1, 1].forEach((s) => { // 领口翻折
      const lapel = box(body, 0.09, 0.2, 0.025, softDark, s * 0.1, 0.52, 0.185);
      lapel.rotation.set(0.15, s * 0.35, s * -0.4);
    });
    [0.34, 0.24].forEach((by) => sph(body, 0.018, softDark, 0.075, by, 0.2));
    cyl(body, 0.24, 0.27, 0.09, softDark, 0, 0.1, 0); // 下摆
    /* 腿：大腿前伸 + 小腿下垂 + 鞋（鞋面圆润 + 鞋底） */
    [-1, 1].forEach((s) => {
      const thigh = capsule(person, 0.088, 0.3, look.pants, s * 0.13, -0.02, 0.22,
        {});
      thigh.rotation.x = Math.PI / 2 - 0.12;
      capsule(person, 0.066, 0.32, look.pants, s * 0.13, -0.28, 0.42);
      cyl(person, 0.07, 0.07, 0.06, "cream", s * 0.13, -0.47, 0.42); // 袜口
      const shoe = sph(person, 0.085, softDark,
        s * 0.13, -0.495, 0.5, { sx: 0.85, sy: 0.55, sz: 1.7 });
      box(person, 0.13, 0.03, 0.3, "cream", s * 0.13, -0.54, 0.5);
    });
    /* 头：圆润微压扁 + 耳朵 + 鼻子 */
    const head = new THREE.Group();
    head.position.set(0, 0.86, 0);
    body.add(head);
    sph(head, 0.24, look.skin, 0, 0.04, 0,
      { sx: 0.97, sy: 0.95, sz: 0.94, cast: true });
    [-1, 1].forEach((s) =>
      sph(head, 0.045, look.skin, s * 0.226, 0.0, 0,
        { sx: 0.45, sy: 0.8, sz: 0.7 }));
    sph(head, 0.025, shade(look.skin, 0.92), 0, -0.027, 0.222, { sy: 0.8 });
    /* 眼睛（深色圆 + 高光，成组眨眼/视线移动）+ 眉毛 */
    const eyes = [];
    [-1, 1].forEach((s) => {
      const eye = new THREE.Group();
      eye.position.set(s * 0.083, 0.04, 0.2);
      head.add(eye);
      sph(eye, 0.031, 0x2a211c, 0, 0, 0, { sx: 0.82, sy: 1.18, sz: 0.5 });
      sph(eye, 0.01, 0xffffff, 0.011, 0.014, 0.011);
      eyes.push(eye);
    });
    const brows = [-1, 1].map((s) => {
      const brow = capsule(head, 0.012, 0.045, look.hair, s * 0.086, 0.113, 0.21);
      brow.rotation.z = Math.PI / 2 + s * 0.12;
      brow.rotation.y = s * 0.25;
      return brow;
    });
    /* 腮红：半透明粉圆片 */
    [-1, 1].forEach((s) => {
      const cheek = new THREE.Mesh(
        cachedGeo("cheek", () => new THREE.CircleGeometry(0.038, 12)),
        cachedMat("cheekMat", () => new THREE.MeshBasicMaterial({
          color: 0xe88a7a, transparent: true, opacity: 0.42, depthWrite: false })));
      cheek.position.set(s * 0.14, -0.05, 0.18);
      cheek.rotation.y = s * 0.55;
      cheek.scale.y = 0.62;
      head.add(cheek);
    });
    /* 嘴型四态：微笑 / 张嘴 / 专注小嘴 / 下弯 */
    const mouths = {};
    const smile = torus(head, 0.038, 0.01, 0x9c5546, 0, -0.068, 0.216,
      { arc: Math.PI, rz: Math.PI });
    mouths.smile = smile;
    const open = new THREE.Group();
    open.position.set(0, -0.095, 0.213);
    head.add(open);
    sph(open, 0.034, 0x7a3b34, 0, 0, 0, { sx: 0.9, sy: 1.15, sz: 0.45 });
    sph(open, 0.022, 0xd98a7a, 0, -0.016, 0.011, { sx: 1, sy: 0.55, sz: 0.4 });
    mouths.open = open;
    mouths.small = torus(head, 0.018, 0.009, 0x9c5546, 0, -0.09, 0.219);
    mouths.frown = torus(head, 0.036, 0.01, 0x9c5546, 0, -0.122, 0.21,
      { arc: Math.PI });
    mouths.flat = capsule(head, 0.01, 0.041, 0x9c5546, 0, -0.09, 0.219,
      { rz: Math.PI / 2 });
    Object.values(mouths).forEach((m) => { m.visible = false; });
    mouths.smile.visible = true;
    this._addHair(head, look, soft, softDark);
    /* 手臂：肩枢轴 + 袖子（外套色）+ 袖口 + 前臂 + 手球 */
    const arms = {};
    [-1, 1].forEach((s) => {
      const shoulder = new THREE.Group();
      shoulder.position.set(s * 0.26, 0.55, 0.01);
      body.add(shoulder);
      sph(shoulder, 0.095, soft, 0, 0.01, 0, { cast: true }); // 肩头
      capsule(shoulder, 0.072, 0.2, soft, 0, -0.16, 0, { cast: true });
      const elbow = new THREE.Group();
      elbow.position.set(0, -0.31, 0);
      shoulder.add(elbow);
      cyl(elbow, 0.062, 0.062, 0.07, softLight, 0, -0.02, 0); // 袖口
      capsule(elbow, 0.055, 0.18, look.skin, 0, -0.16, 0, { cast: true });
      sph(elbow, 0.064, look.skin, 0, -0.32, 0.01, { sy: 0.9, cast: true });
      arms[s < 0 ? "left" : "right"] = { shoulder, elbow };
    });
    /* 喝水杯（idle 偶发动作时出现在右手） */
    const sipCup = new THREE.Group();
    sipCup.position.set(-0.12, -0.34, 0.05);
    sipCup.visible = false;
    arms.right.elbow.add(sipCup);
    cyl(sipCup, 0.05, 0.042, 0.12, "cream", 0, 0.02, 0);
    cyl(sipCup, 0.043, 0.043, 0.01, 0x6b4a30, 0, 0.075, 0);
    return { person, body, head, arms, eyes, brows, mouths, sipCup,
             torsoMesh: torso };
  }

  _addHair(head, look, soft, softDark) {
    const hair = look.hair, style = look.style, kind = look.hairKind;
    /* 发盖 + 刘海分片 */
    sph(head, 0.249, hair, 0, 0.1, -0.041,
      { sx: 0.99, sy: 0.92, sz: 0.97, cast: true });
    if (kind !== "spiky") {
      [-0.136, -0.045, 0.045, 0.136].forEach((fx, i) => {
        sph(head, 0.077, hair, fx, 0.19 - Math.abs(fx) * 0.25, 0.154,
          { sx: 1.05, sy: 0.72, sz: 0.72, rz: (i - 1.5) * 0.14 });
      });
    }
    if (kind === "bun") {
      sph(head, 0.104, hair, 0, 0.326, -0.09, { cast: true });
      torus(head, 0.063, 0.02, soft, 0, 0.272, -0.072, { rx: 0.7 }); // 发圈
    }
    if (kind === "ponytail") {
      const tail = capsule(head, 0.068, 0.27, hair, 0.09, 0.072, -0.272,
        { cast: true });
      tail.rotation.set(0.35, 0, -0.28);
      sph(head, 0.045, soft, 0.027, 0.272, -0.181);
    }
    if (kind === "long") {
      const back = sph(head, 0.245, hair, 0, -0.109, -0.118,
        { sx: 0.95, sy: 1.35, sz: 0.62, cast: true });
      [-1, 1].forEach((s) =>
        capsule(head, 0.056, 0.31, hair, s * 0.208, -0.127, 0.018,
          { cast: true }));
    }
    if (kind === "bob") {
      sph(head, 0.254, hair, 0, -0.018, -0.063,
        { sx: 1.0, sy: 1.02, sz: 0.95, cast: true });
      // 脸部重新露出：发盖已在头后，靠位置错开
    }
    if (kind === "spiky") {
      for (let i = 0; i < 6; i++) {
        const spike = new THREE.Mesh(
          cachedGeo("spike", () => new THREE.ConeGeometry(0.056, 0.2, 10)),
          mat(hair));
        spike.position.set(-0.145 + i * 0.058, 0.326, -0.027 + (i % 2) * 0.054);
        spike.rotation.z = -0.4 + i * 0.16;
        spike.castShadow = true;
        head.add(spike);
      }
    }
    /* 配饰（岗位区分） */
    if (style === "maker" || style === "cap") { // 鸭舌帽
      sph(head, 0.258, soft, 0, 0.19, -0.009,
        { sx: 1, sy: 0.68, sz: 1, cast: true });
      const brim = cyl(head, 0.145, 0.163, 0.028, softDark, 0, 0.23, 0.21,
        { cast: true });
      brim.scale.set(1.15, 1, 1.05);
      brim.rotation.x = -0.18; // 微上倾约 10°，前缘下表面抬至 0.247，露出眉眼
      sph(head, 0.032, softDark, 0, 0.36, -0.009);
    }
    if (style === "visor") {
      torus(head, 0.236, 0.036, soft, 0, 0.188, -0.009,
        { rx: Math.PI / 2 - 0.22 });
      const peak = box(head, 0.326, 0.025, 0.18, softDark, 0, 0.2, 0.272);
      peak.rotation.x = -0.08; // 微上倾，前缘抬高约 0.007，露出眉眼
    }
    if (style === "bow") {
      [-1, 1].forEach((s) => {
        const wing = sph(head, 0.082, soft, s * 0.09, 0.344, 0.054,
          { sx: 1.3, sy: 0.62, sz: 0.5 });
        wing.rotation.z = s * 0.45;
      });
      sph(head, 0.041, softDark, 0, 0.344, 0.063);
    }
    if (style === "commander" || style === "headset") { // 耳麦
      torus(head, 0.249, 0.024, 0x2c3444, 0, 0.09, 0,
        { arc: Math.PI });
      [-1, 1].forEach((s) => {
        const cup = cyl(head, 0.077, 0.077, 0.05, 0x2c3444, s * 0.24, 0.018, 0,
          { rz: Math.PI / 2 });
        cyl(head, 0.05, 0.05, 0.055, soft, s * 0.245, 0.018, 0,
          { rz: Math.PI / 2 });
      });
      const mic = cyl(head, 0.012, 0.012, 0.235, 0x2c3444, -0.163, -0.072, 0.118);
      mic.rotation.set(-0.45, 0, 0.95);
      sph(head, 0.031, 0x2c3444, -0.063, -0.118, 0.19);
      sph(head, 0.013, 0, -0.063, -0.118, 0.217,
        { material: emissiveMat(0x4caf7d, 1.8) });
    }
    if (style === "scholar" || style === "glasses" || style === "inspector") {
      [-1, 1].forEach((s) => {
        torus(head, 0.062, 0.01, 0x3a3230, s * 0.084, 0.04, 0.216);
        const temple = box(head, 0.013, 0.013, 0.2, 0x3a3230, s * 0.145, 0.063, 0.118);
        temple.rotation.y = s * 0.32;
      });
      box(head, 0.045, 0.012, 0.012, 0x3a3230, 0, 0.056, 0.219);
    }
    if (style === "inspector" || style === "scarf") { // 围巾
      torus(head, 0.17, 0.055, soft, 0, -0.235, 0.01, { rx: Math.PI / 2 });
      const tail = rbox(head, 0.12, 0.3, 0.04, 0.018, soft, 0.11, -0.44, 0.16);
      tail.rotation.x = 0.1;
      box(head, 0.12, 0.05, 0.045, softDark, 0.11, -0.56, 0.175);
    }
  }

  /* 岗位道具：总控平板 / 研究书堆 / 制作数位板 / 审查印章 / 通用笔记本 */
  _addProps(group, role, look, soft, actor) {
    const style = look.style;
    actor.propAnim = {};
    if (style === "commander" || role.role === "controller") {
      const tablet = new THREE.Group();
      tablet.position.set(0.52, 0.83, 0.52);
      tablet.rotation.set(-0.55, -0.35, 0);
      group.add(tablet);
      rbox(tablet, 0.42, 0.3, 0.03, 0.015, 0x2c3444, 0, 0.15, 0, {});
      const tScreen = canvasTexture(256, 176, (ctx, w, h) => {
        ctx.fillStyle = "#16283c"; ctx.fillRect(0, 0, w, h);
        ctx.fillStyle = "#ffd98a"; ctx.font = `bold 26px ${FONT_STACK}`;
        ctx.fillText("指挥", 18, 40);
        for (let i = 0; i < 4; i++) {
          ctx.fillStyle = ["#7fd4a8", "#9fc8ea", "#d9a04e", "#c9a8e8"][i];
          ctx.beginPath(); ctx.arc(34, 74 + i * 26, 8, 0, 7); ctx.fill();
          ctx.fillRect(56, 66 + i * 26, 90 + (i * 37) % 70, 12);
        }
      });
      plane(tablet, 0.38, 0.26, new THREE.MeshBasicMaterial({
        map: tScreen.texture }), 0, 0.15, 0.018);
      box(group, 0.2, 0.03, 0.14, "metal", 0.52, 0.84, 0.56);
    } else if (style === "scholar" || style === "glasses" || role.role === "research") {
      const cols = [0x8a5f4d, 0x5f7386, 0x7d8b74];
      cols.forEach((c, i) => {
        const book = rbox(group, 0.36 - i * 0.04, 0.055, 0.27, 0.012, c,
          -0.75, 0.855 + i * 0.057, 0.25, {});
        book.rotation.y = (i - 1) * 0.16;
        box(group, 0.3 - i * 0.04, 0.04, 0.24, "paper", -0.745, 0.855 + i * 0.057, 0.25,
          { ry: (i - 1) * 0.16 });
      });
      /* 手持书（busy-read 时举起翻页） */
      const held = new THREE.Group();
      held.position.set(-0.22, 1.08, 0.28);
      held.rotation.x = -0.5;
      held.visible = false;
      group.add(held);
      rbox(held, 0.52, 0.38, 0.035, 0.015, 0x8a5f4d, 0, 0, -0.015);
      [-1, 1].forEach((s) => {
        const page = plane(held, 0.24, 0.34,
          mat(0xf7f1e0, 0.95), s * 0.125, 0, 0.008, { ry: s * -0.1 });
        page.material = cachedMat("pageMat", () => new THREE.MeshStandardMaterial({
          color: 0xf7f1e0, roughness: 0.95, side: THREE.DoubleSide }));
      });
      const flipPivot = new THREE.Group();
      flipPivot.position.set(0, 0, 0.014);
      held.add(flipPivot);
      const flipPage = plane(flipPivot, 0.24, 0.34,
        cachedMat("pageMat", () => new THREE.MeshStandardMaterial({
          color: 0xfffaf0, roughness: 0.95, side: THREE.DoubleSide })),
        0.12, 0, 0);
      actor.propAnim.heldBook = held;
      actor.propAnim.flipPivot = flipPivot;
      const lens = torus(group, 0.085, 0.016, 0xc9a227, 0.55, 0.88, 0.62,
        { rx: Math.PI / 2 - 0.3, metal: 0.6, rough: 0.35 });
      const handle = cyl(group, 0.016, 0.016, 0.2, "woodDark", 0.65, 0.85, 0.72);
      handle.rotation.set(1.1, 0, -0.7);
    } else if (style === "maker" || style === "cap" || role.role === "production") {
      actor.keyboardGroup.position.set(-0.1, 0, -0.22); // 键盘后移，数位板进手可达区
      const pad = rbox(group, 0.54, 0.03, 0.38, 0.015, 0x2c3444, -0.02, 0.845, 0.48,
        {});
      pad.rotation.y = -0.16;
      const padScreen = canvasTexture(256, 176, (ctx, w, h) => {
        ctx.fillStyle = "#dcebf2"; ctx.fillRect(0, 0, w, h);
        ctx.fillStyle = "#d9a05f";
        ctx.beginPath(); ctx.arc(80, 66, 34, 0, 7); ctx.fill();
        ctx.fillStyle = "#7d8b74";
        ctx.beginPath();
        ctx.moveTo(0, h); ctx.quadraticCurveTo(90, 70, 170, h); ctx.fill();
        ctx.fillStyle = "#54627a";
        ctx.beginPath();
        ctx.moveTo(110, h); ctx.quadraticCurveTo(190, 90, w, h); ctx.fill();
      });
      const ps = plane(group, 0.47, 0.32, new THREE.MeshBasicMaterial({
        map: padScreen.texture }), -0.02, 0.862, 0.48, { rx: -Math.PI / 2 });
      ps.rotation.z = 0.16;
      const pen = cyl(group, 0.013, 0.017, 0.3, 0xd9a05f, 0.18, 0.88, 0.42);
      pen.rotation.set(0.4, 0, 1.15);
      [0xb07055, 0xd9a05f, 0x7d8b74, 0x5f7386].forEach((c, i) =>
        box(group, 0.07, 0.17, 0.015, c, -0.78 + i * 0.085, 0.91, 0.14,
          { rx: -0.15 }));
    } else if (style === "inspector" || role.role === "review") {
      actor.keyboardGroup.position.set(-0.12, 0, -0.16);
      actor.mouseMesh.position.set(0.52, 0.855, 0.3);
      /* 待审文件 + 印章（busy-stamp 时印章随手下压，落点出现印记） */
      box(group, 0.4, 0.015, 0.52, "paper", 0.18, 0.835, 0.5, { ry: -0.08 });
      const imprint = cyl(group, 0.075, 0.075, 0.006, 0xc9503f, 0.18, 0.848, 0.45);
      imprint.material = new THREE.MeshStandardMaterial({ color: 0xc9503f,
        transparent: true, opacity: 0, roughness: 0.9 });
      actor.propAnim.imprint = imprint;
      const stamp = new THREE.Group();
      stamp.position.set(0.18, 0.83, 0.45);
      group.add(stamp);
      cyl(stamp, 0.07, 0.08, 0.05, 0xc9503f, 0, 0.025, 0);
      cyl(stamp, 0.028, 0.04, 0.09, "woodDark", 0, 0.09, 0);
      sph(stamp, 0.05, "woodDark", 0, 0.16, 0);
      actor.propAnim.stamp = stamp;
      cyl(group, 0.1, 0.1, 0.022, 0xe8d9dc, 0.52, 0.838, 0.62);
      const board = rbox(group, 0.34, 0.46, 0.025, 0.012, "woodDark",
        -0.76, 1.0, 0.24, {});
      board.rotation.set(-0.32, 0.3, 0);
      const paper = box(group, 0.28, 0.4, 0.012, "paper", -0.755, 1.01, 0.265);
      paper.rotation.set(-0.32, 0.3, 0);
    } else {
      const nb = rbox(group, 0.38, 0.04, 0.28, 0.012, "walnut", -0.74, 0.845, 0.38,
        {});
      nb.rotation.y = 0.18;
      box(group, 0.33, 0.045, 0.24, "paper", -0.74, 0.85, 0.38, { ry: 0.18 });
      cyl(group, 0.035, 0.035, 0.012, "cream", -0.74, 0.878, 0.38);
    }
  }

  /* 面部表情随状态（嘴型/眉毛目标角） */
  _applyFace(actor, state) {
    const mouthKind = { busy: actor.kind === "command" ? "open" : "small",
      attention: "open", celebrate: "open", failed: "frown",
      queued: "flat", idle: "smile", offline: "small" }[state] || "smile";
    Object.entries(actor.mouths).forEach(([k, m]) => {
      m.visible = k === mouthKind;
    });
    actor.browTarget = { busy: 0.38, attention: -0.3, celebrate: -0.35,
      failed: -0.45, queued: 0.1, idle: 0, offline: 0.15 }[state] || 0;
    actor.mouthKind = mouthKind;
  }

  /* ================= 白板 / 显示器（真实状态内容） ================= */
  _paintBoard(force) {
    if (!this.board) return;
    const sig = this.theme + "|" + this.lineName + "|" + this.roles.map((r) =>
      r.name + ":" + r.state + ":" + r.label).join(",");
    if (!force && sig === this._boardSig) return;
    this._boardSig = sig;
    const B = THEMES[this.theme].board;
    const { ctx, canvas, texture } = this.board;
    const w = canvas.width, h = canvas.height;
    ctx.fillStyle = B.bg; ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = "rgba(120,140,160,.12)";
    for (let gx = 64; gx < w; gx += 64) ctx.fillRect(gx, 0, 1, h);
    ctx.fillStyle = B.ink;
    ctx.font = `bold 52px ${FONT_STACK}`;
    ctx.fillText(this.lineName || "未选择业务线", 40, 76);
    const busy = this.roles.filter((r) => r.state === "busy").length;
    const attn = this.roles.filter((r) => r.state === "attention").length;
    ctx.font = `30px ${FONT_STACK}`;
    ctx.fillStyle = B.sub;
    ctx.fillText(`岗位 ${this.roles.length} 个 · 忙碌 ${busy} · 需处理 ${attn}`,
      40, 126);
    ctx.strokeStyle = "rgba(160,120,80,.55)"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(40, 148); ctx.lineTo(w - 40, 148); ctx.stroke();
    const stateCss = (st) =>
      "#" + (STATE_COLORS[st] || 0x93a5ba).toString(16).padStart(6, "0");
    if (this.roles.length > 4) {
      /* 大号计数块：总数 / 忙碌 / 需处理 / 失败（真实状态计数） */
      const failed = this.roles.filter((r) => r.state === "failed").length;
      const tiles = [
        [this.roles.length, "岗位总数", B.ink],
        [busy, "忙碌中", stateCss("busy")],
        [attn, "需处理", stateCss("attention")],
        [failed, "失败待重试", stateCss("failed")],
      ];
      const tileW = (w - 80 - 48) / 4, tileY = 178, tileH = 158;
      tiles.forEach(([num, cap, color], i) => {
        const x = 40 + i * (tileW + 16);
        ctx.fillStyle = "rgba(120,140,160,.10)";
        ctx.beginPath(); ctx.roundRect(x, tileY, tileW, tileH, 16); ctx.fill();
        ctx.strokeStyle = "rgba(160,120,80,.45)"; ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.roundRect(x, tileY, tileW, tileH, 16); ctx.stroke();
        ctx.fillStyle = color; ctx.textAlign = "center";
        ctx.font = `bold 88px ${FONT_STACK}`;
        ctx.fillText(String(num), x + tileW / 2, tileY + 98);
        ctx.fillStyle = B.sub; ctx.font = `28px ${FONT_STACK}`;
        ctx.fillText(cap, x + tileW / 2, tileY + 138);
        ctx.textAlign = "left";
      });
      /* 状态图例：只列实际出现的状态及个数，两行以内排满下半幅 */
      const present = Object.keys(STATE_TEXT).filter((st) =>
        this.roles.some((r) => r.state === st));
      ctx.fillStyle = B.sub; ctx.font = `26px ${FONT_STACK}`;
      ctx.fillText("状态图例", 40, 392);
      present.forEach((st, i) => {
        const count = this.roles.filter((r) => r.state === st).length;
        const x = 40 + (i % 4) * ((w - 80) / 4);
        const y = 444 + Math.floor(i / 4) * 52;
        ctx.fillStyle = stateCss(st);
        ctx.beginPath(); ctx.arc(x + 14, y - 10, 13, 0, 7); ctx.fill();
        ctx.fillStyle = B.ink; ctx.font = `29px ${FONT_STACK}`;
        ctx.fillText(`${STATE_TEXT[st]} ${count}`, x + 40, y);
      });
    } else {
      /* <=4 岗：只留岗位名 + 状态（label 已在气泡/检查器，不在白板重复） */
      this.roles.forEach((r, i) => {
        const y = 232 + (4 - this.roles.length) * 37 + i * 74; // 行组垂直居中
        const c = stateCss(r.state);
        ctx.fillStyle = c;
        ctx.beginPath(); ctx.arc(62, y - 12, 16, 0, 7); ctx.fill();
        ctx.fillStyle = B.ink;
        ctx.font = `bold 38px ${FONT_STACK}`;
        ctx.fillText(r.name || r.role || "岗位", 98, y);
        ctx.font = `32px ${FONT_STACK}`;
        ctx.fillStyle = c;
        ctx.fillText(STATE_TEXT[r.state] || "", 560, y);
      });
    }
    const now = new Date();
    ctx.font = `25px ${FONT_STACK}`;
    ctx.fillStyle = B.sub;
    ctx.fillText("状态来自后端实时数据 · " +
      String(now.getHours()).padStart(2, "0") + ":" +
      String(now.getMinutes()).padStart(2, "0"), 40, h - 28);
    texture.needsUpdate = true;
  }

  _wrapText(ctx, text, x, y, maxW, lineH, maxLines) {
    const chars = String(text || "").split("");
    let line = "", lines = 0;
    for (const ch of chars) {
      if (ctx.measureText(line + ch).width > maxW && line) {
        ctx.fillText(line, x, y + lines * lineH);
        line = ch; lines++;
        if (lines >= maxLines) return;
      } else line += ch;
    }
    if (line && lines < maxLines) ctx.fillText(line, x, y + lines * lineH);
  }

  _paintScreens(actor, role, t) {
    actor.lastScreen = t;
    const state = role.state || "idle";
    const softCss = "#" + actor.look.soft.toString(16).padStart(6, "0");
    const stateCss = "#" + (STATE_COLORS[state] || 0x93a5ba).toString(16).padStart(6, "0");
    const { ctx, canvas, texture } = actor.monitor;
    const w = canvas.width, h = canvas.height;
    const bg = { busy: "#12283c", attention: "#2a2c1e", failed: "#2c1e26",
      celebrate: "#1c2f3a", queued: "#16283c", idle: "#182a3e",
      offline: "#12181f" }[state] || "#16283c";
    ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
    if (this.roles.length > 4) {
      ctx.fillStyle = stateCss;
      ctx.beginPath(); ctx.roundRect(52, 34, w - 104, h - 118, 18); ctx.fill();
      ctx.fillStyle = "rgba(240,246,252,.96)";
      ctx.font = `bold 46px ${FONT_STACK}`;
      ctx.textAlign = "center";
      ctx.fillText(STATE_TEXT[state] || "", w / 2, h - 34);
      ctx.textAlign = "left";
    } else {
    ctx.fillStyle = softCss; ctx.fillRect(0, 0, w, 40);
    ctx.fillStyle = "rgba(255,255,255,.92)";
    ctx.font = `bold 21px ${FONT_STACK}`;
    ctx.fillText((role.name || "岗位") + " · " + (STATE_TEXT[state] || ""), 14, 28);
    ctx.fillStyle = stateCss;
    ctx.beginPath(); ctx.arc(w - 26, 20, 9, 0, 7); ctx.fill();
    const label = String(role.label || "");
    if (state === "busy") {
      const scroll = (t * 26) % 26;
      if (actor.kind === "command") {
        for (let i = 0; i < 4; i++) {
          const y = 78 + i * 38;
          ctx.fillStyle = ["#7fd4a8", "#9fc8ea", "#d9a04e", "#c9a8e8"][i];
          ctx.beginPath(); ctx.arc(34, y - 7, 9, 0, 7); ctx.fill();
          ctx.fillStyle = "rgba(216,230,242,.85)";
          ctx.fillRect(58, y - 15, 110 + ((i * 53 + actor.look.seed) % 80), 13);
          ctx.fillStyle = "rgba(127,212,168,.9)";
          const bw = 60 + Math.abs(Math.sin(t * 1.4 + i * 1.7)) * 130;
          ctx.fillRect(58, y + 5, bw, 7);
        }
      } else if (actor.kind === "make") {
        ctx.fillStyle = "#dcebf2"; ctx.fillRect(18, 56, 230, 150);
        ctx.fillStyle = "#d9a05f";
        ctx.beginPath(); ctx.arc(90, 110, 36, 0, 7); ctx.fill();
        ctx.fillStyle = "#7d8b74";
        ctx.beginPath();
        ctx.moveTo(18, 206); ctx.quadraticCurveTo(110, 110, 190, 206); ctx.fill();
        ctx.fillStyle = "#54627a";
        ctx.beginPath();
        ctx.moveTo(130, 206); ctx.quadraticCurveTo(200, 130, 248, 206); ctx.fill();
        const cxp = 133 + Math.cos(t * 2.2) * 62, cyp = 128 + Math.sin(t * 2.2) * 40;
        ctx.strokeStyle = "#2c3850"; ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.arc(cxp, cyp, 11, 0, 7); ctx.stroke();
        ["#b07055", "#d9a05f", "#7d8b74", "#5f7386", "#9a7fd4"].forEach((c, i) => {
          ctx.fillStyle = c; ctx.fillRect(272, 58 + i * 31, 34, 24);
        });
      } else if (actor.kind === "stamp") {
        const done = Math.floor(t * 0.9) % 6;
        for (let i = 0; i < 5; i++) {
          const y = 72 + i * 32;
          ctx.strokeStyle = "rgba(216,230,242,.7)"; ctx.lineWidth = 2.5;
          ctx.strokeRect(26, y - 16, 20, 20);
          if (i < done) {
            ctx.strokeStyle = "#7fd4a8"; ctx.lineWidth = 4;
            ctx.beginPath();
            ctx.moveTo(29, y - 6); ctx.lineTo(35, y); ctx.lineTo(45, y - 14);
            ctx.stroke();
          }
          ctx.fillStyle = "rgba(216,230,242,.8)";
          ctx.fillRect(62, y - 13, 150 + ((i * 61) % 90), 12);
        }
      } else { // read / type：文档或代码行滚动
        const cols = actor.kind === "read"
          ? ["#d8e6f2", "#d8e6f2", "#ffd98a", "#d8e6f2"]
          : ["#7fd4a8", "#9fc8ea", "#d8e6f2", "#c9a8e8"];
        for (let i = 0; i < 8; i++) {
          const y = 62 + i * 26 - scroll;
          if (y < 48 || y > h - 16) continue;
          ctx.fillStyle = cols[i % 4];
          ctx.globalAlpha = 0.55 + (i % 3) * 0.2;
          const indent = actor.kind === "type" ? (i % 3) * 26 : (i % 2) * 14;
          ctx.fillRect(20 + indent, y, 90 + ((i * 67 + actor.look.seed) % 190), 10);
          ctx.globalAlpha = 1;
        }
        if (actor.kind === "type" && Math.floor(t * 2) % 2 === 0) {
          ctx.fillStyle = "#ffd98a"; ctx.fillRect(24, h - 34, 11, 18);
        }
      }
      /* 底部不确定进度条（表示执行中，不冒充真实百分比） */
      ctx.fillStyle = "rgba(255,255,255,.14)";
      ctx.fillRect(0, h - 9, w, 9);
      ctx.fillStyle = stateCss;
      const px = ((t * 0.55) % 1.3 - 0.15) * w;
      ctx.fillRect(px, h - 9, w * 0.28, 9);
    } else if (state === "idle") {
      const now = new Date();
      ctx.fillStyle = "rgba(240,246,252,.95)";
      ctx.font = `bold 64px ${FONT_STACK}`;
      ctx.textAlign = "center";
      ctx.fillText(String(now.getHours()).padStart(2, "0") + ":" +
        String(now.getMinutes()).padStart(2, "0"), w / 2, 128);
      ctx.font = `24px ${FONT_STACK}`;
      ctx.fillStyle = "rgba(190,210,228,.85)";
      ctx.fillText(label || "空闲待命", w / 2, 172);
      ctx.textAlign = "left";
    } else if (state === "offline") {
      ctx.fillStyle = "rgba(170,185,200,.9)";
      ctx.font = `bold 34px ${FONT_STACK}`;
      ctx.textAlign = "center";
      ctx.fillText("线已停止", w / 2, 118);
      ctx.font = `23px ${FONT_STACK}`;
      ctx.fillStyle = "rgba(140,158,175,.8)";
      ctx.fillText("Z z z", w / 2, 162);
      ctx.textAlign = "left";
    } else {
      const icon = { attention: "!", failed: "✕", celebrate: "✓",
        queued: "◷" }[state] || "•";
      ctx.fillStyle = stateCss;
      ctx.beginPath(); ctx.arc(64, 112, 38, 0, 7); ctx.fill();
      ctx.fillStyle = "#16283c";
      ctx.font = "bold 46px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(icon, 64, 128);
      ctx.textAlign = "left";
      ctx.fillStyle = "rgba(240,246,252,.95)";
      ctx.font = `bold 27px ${FONT_STACK}`;
      ctx.fillText(STATE_TEXT[state] || "", 122, 102);
      ctx.font = `23px ${FONT_STACK}`;
      ctx.fillStyle = "rgba(200,218,235,.9)";
      this._wrapText(ctx, label, 122, 140, w - 140, 32, 3);
      if (state === "celebrate") {
        ctx.fillStyle = "#ffd98a"; ctx.font = "30px sans-serif";
        ctx.fillText("★ ★ ★", 122, 212);
      }
      if (state === "queued") {
        for (let i = 0; i < 3; i++) {
          ctx.fillStyle = i === Math.floor(t * 2) % 3
            ? stateCss : "rgba(255,255,255,.25)";
          ctx.beginPath(); ctx.arc(140 + i * 30, 204, 8, 0, 7); ctx.fill();
        }
      }
    }
    }
    texture.needsUpdate = true;

    /* 副屏：数据图表（忙碌时柱高起伏，空闲时暗淡静态） */
    const c2 = actor.monitor2.ctx, w2 = actor.monitor2.canvas.width,
      h2 = actor.monitor2.canvas.height;
    c2.fillStyle = state === "offline" ? "#10161d" : "#142636";
    c2.fillRect(0, 0, w2, h2);
    c2.fillStyle = softCss; c2.fillRect(0, 0, w2, 34);
    if (this.roles.length <= 4) {
      c2.fillStyle = "rgba(255,255,255,.92)";
      c2.font = `bold 19px ${FONT_STACK}`;
      c2.fillText("进度概览", 12, 24);
    }
    const rnd = mulberry(actor.look.seed);
    const base = Array.from({ length: 7 }, () => 0.3 + rnd() * 0.6);
    base.forEach((v, i) => {
      const live = state === "busy"
        ? v * (0.75 + Math.abs(Math.sin(t * 2 + i * 1.3)) * 0.45) : v * 0.8;
      const bh = live * 130;
      c2.fillStyle = state === "busy" ? "#7fd4a8" : "rgba(140,170,195,.55)";
      c2.beginPath();
      c2.roundRect(24 + i * 40, h2 - 34 - bh, 26, bh, 4);
      c2.fill();
    });
    c2.strokeStyle = "rgba(255,217,138,.9)"; c2.lineWidth = 3;
    c2.beginPath();
    base.forEach((v, i) => {
      const y = h2 - 44 - v * 120 -
        (state === "busy" ? Math.sin(t * 2.4 + i) * 9 : 0);
      if (i === 0) c2.moveTo(37, y); else c2.lineTo(37 + i * 40, y);
    });
    c2.stroke();
    actor.monitor2.texture.needsUpdate = true;
  }

  /* ================= 角色动画（真实状态驱动，姿态混合+缓动） ================= */
  _animateActor(actor, t, dt) {
    const p = actor.phase;
    const state = actor.state || "idle";
    const breathe = Math.sin(t * (state === "offline" ? 0.9 : 1.7) + p);
    /* 基础姿态目标（无高频振荡，靠混合平滑过渡） */
    const T = { bodyY: breathe * 0.01, bodyRX: 0.05, bodyRZ: 0,
      headRX: 0.1, headRY: Math.sin(t * 0.45 + p) * 0.2, headRZ: 0,
      lsx: -0.82, lsz: 0.3, lex: -0.55, rsx: -0.82, rsz: -0.3, rex: -0.55,
      gazeX: 0, gazeY: 0 };
    let drink = 0, stretch = 0;
    if (state === "busy") {
      T.bodyRX = 0.13; T.headRX = 0.24;
      if (actor.kind === "command") {
        const step = Math.floor(t / 1.7 + p) % 3;
        const dir = [-0.55, 0, 0.55][step];
        T.headRY = dir * 0.8; T.headRX = 0.05;
        T.rsx = -1.5; T.rsz = -0.25 - dir * 0.55; T.rex = -0.12;
        T.lsx = -0.75; T.lsz = 0.42; T.lex = -0.85;
        T.bodyRZ = dir * 0.05;
      } else if (actor.kind === "read") {
        T.headRX = 0.4; T.headRY = Math.sin(t * 0.85 + p) * 0.26;
        T.lsx = -1.0; T.lsz = 0.38; T.lex = -0.75;
        T.rsx = -1.0; T.rsz = -0.38; T.rex = -0.75;
        T.gazeY = -0.012;
      } else if (actor.kind === "stamp") {
        T.headRX = 0.34; T.headRY = 0.18;
        T.rsx = -0.95; T.rsz = -0.42; T.rex = -0.5;
        T.lsx = -0.85; T.lsz = 0.34; T.lex = -0.6;
      } else if (actor.kind === "make") {
        T.headRX = 0.3; T.headRY = 0.22; T.headRZ = 0.08;
        T.rsx = -0.9; T.rsz = -0.4; T.rex = -0.62;
        T.lsx = -0.8; T.lsz = 0.36; T.lex = -0.7;
        T.gazeX = 0.014; T.gazeY = -0.012;
      } else { // type
        T.headRX = 0.22; T.headRY = Math.sin(t * 1.6 + p) * 0.1;
        T.gazeX = 0.01; T.gazeY = -0.008;
      }
    } else if (state === "attention") {
      T.rsx = -2.85; T.rsz = -0.3; T.rex = -0.08;
      T.lsx = -0.7; T.lex = -0.7;
      T.headRX = -0.1; T.headRY = Math.sin(t * 1.3 + p) * 0.35;
      T.bodyRX = 0.0; T.gazeY = 0.012;
    } else if (state === "failed") {
      T.headRX = 0.52; T.bodyRX = 0.24;
      T.headRY = Math.sin(t * 1.1 + p) * 0.14; // 缓慢摇头
      T.lsx = -0.45; T.lsz = 0.16; T.lex = -0.35;
      T.rsx = -0.45; T.rsz = -0.16; T.rex = -0.35;
      T.gazeY = -0.016;
    } else if (state === "celebrate") {
      T.lsx = -2.75; T.lsz = 0.6; T.lex = -0.2;
      T.rsx = -2.75; T.rsz = -0.6; T.rex = -0.2;
      T.headRX = -0.14; T.headRY = Math.sin(t * 3.2 + p) * 0.22;
      T.bodyRX = -0.04;
    } else if (state === "queued") {
      T.headRX = 0.16; T.headRY = Math.sin(t * 0.6 + p) * 0.34;
      T.headRZ = Math.sin(t * 0.6 + p) * 0.06;
      T.rsx = -0.85; T.rex = -0.65;
    } else if (state === "offline") {
      T.headRX = 0.5; T.headRZ = 0.2; T.bodyRX = 0.26;
      T.lsx = -1.05; T.lsz = 0.22; T.lex = -0.25;
      T.rsx = -1.05; T.rsz = -0.22; T.rex = -0.25;
      T.headRY = 0.12;
    } else { // idle：张望 + 偶发喝水/伸懒腰（不假忙碌）
      const cycle = (t / 17 + p * 0.11) % 1;
      drink = envelope(cycle, 0.48, 0.55, 0.66, 0.73);
      stretch = envelope(cycle, 0.84, 0.885, 0.93, 0.975);
      T.bodyRX = 0.03 - stretch * 0.16;
      T.headRX = 0.06 - drink * 0.24 - stretch * 0.22;
      T.headRY = Math.sin(t * 0.4 + p) * 0.3 * (1 - drink) * (1 - stretch);
      if (drink > 0.02) {
        T.rsx = lerp(T.rsx, -1.55, drink);
        T.rsz = lerp(T.rsz, -0.12, drink);
        T.rex = lerp(T.rex, -2.25, drink);
      }
      if (stretch > 0.02) {
        T.lsx = lerp(T.lsx, -2.95, stretch); T.lsz = lerp(T.lsz, 0.5, stretch);
        T.rsx = lerp(T.rsx, -2.95, stretch); T.rsz = lerp(T.rsz, -0.5, stretch);
        T.lex = lerp(T.lex, -0.15, stretch); T.rex = lerp(T.rex, -0.15, stretch);
        T.bodyY += stretch * 0.03;
      }
    }
    /* 姿态混合（帧率无关阻尼） */
    if (!actor.pose) actor.pose = Object.assign({}, T);
    const k = dt >= 1 ? 1 : 1 - Math.exp(-dt * 7.5);
    for (const key in T) actor.pose[key] += (T[key] - actor.pose[key]) * k;
    const P = actor.pose;
    /* 叠加振荡层（打字/敲击/挥手/跳跃等小幅动作） */
    let { lsx, lsz, lex, rsx, rsz, rex } = P;
    let bodyY = P.bodyY, headRX = P.headRX, headRY = P.headRY;
    let squashY = 1, squashXZ = 1;
    if (state === "busy") {
      const fast = Math.sin(t * 9.5 + p), fast2 = Math.sin(t * 9.5 + p + Math.PI);
      if (actor.kind === "type") {
        lsx += fast * 0.055; lex += fast2 * 0.13;
        rsx += fast2 * 0.055; rex += fast * 0.13;
        headRX += Math.abs(fast) * 0.02;
        bodyY += Math.abs(fast) * 0.006;
      } else if (actor.kind === "make") {
        rsx += Math.sin(t * 3.6 + p) * 0.09;
        rsz += Math.cos(t * 3.6 + p) * 0.11;
        rex += Math.sin(t * 3.6 + p + 1) * 0.08;
      } else if (actor.kind === "stamp") {
        const press = Math.pow(Math.max(0, Math.sin(t * 2.7 + p)), 3);
        rsx -= press * 0.34; rex += press * 0.22;
        headRX += press * 0.05;
        const stamp = actor.propAnim.stamp;
        if (stamp) {
          const lift = Math.sin(clamp(press, 0, 1) * Math.PI);
          stamp.position.set(0.18,
            0.83 + lift * 0.1 - press * 0.005, 0.45);
          stamp.rotation.x = -lift * 0.12;
        }
        if (actor.propAnim.imprint) {
          actor.propAnim.imprint.material.opacity =
            clamp((press - 0.72) * 3.2, 0, 1) * 0.85;
        }
      } else if (actor.kind === "read") {
        const flip = (t * 0.32 + p * 0.1) % 1;
        if (actor.propAnim.flipPivot) {
          actor.propAnim.flipPivot.rotation.y =
            -Math.PI * smooth(0.62, 0.92, flip) *
            (1 - smooth(0.97, 1.0, flip));
        }
        rex += Math.max(0, Math.sin(t * 2.0 + p)) * 0.1;
      } else if (actor.kind === "command") {
        rsx += Math.sin(t * 2.8 + p) * 0.1;
        bodyY += Math.abs(Math.sin(t * 2.8 + p)) * 0.012;
        if (actor.mouths.open.visible) {
          actor.mouths.open.scale.y = 0.65 + Math.abs(Math.sin(t * 6.5 + p)) * 0.65;
        }
      }
    } else if (state === "attention") {
      rsz += Math.sin(t * 6.2 + p) * 0.168;
      bodyY += Math.abs(Math.sin(t * 3.4 + p)) * 0.02;
    } else if (state === "celebrate") {
      const jump = Math.pow(Math.abs(Math.sin(t * 4.6 + p)), 1.4);
      bodyY += jump * 0.05;
      squashY = 0.94 + jump * 0.1; // 落地压扁、腾空拉伸
      squashXZ = 1.05 - jump * 0.05;
      lsz += Math.sin(t * 9 + p) * 0.14;
      rsz -= Math.sin(t * 9 + p) * 0.14;
    } else if (state === "queued") {
      rex += Math.max(0, Math.sin(t * 5.2 + p)) * 0.09; // 手指轻敲等待
    }
    if (actor.propAnim.heldBook) {
      actor.propAnim.heldBook.visible = state === "busy" && actor.kind === "read";
    }
    actor.sipCup.visible = drink > 0.04;
    if (actor.sipCup.visible) actor.sipCup.scale.setScalar(Math.max(drink, 0.01));
    /* 应用姿态 */
    actor.body.position.y = bodyY;
    actor.body.rotation.set(P.bodyRX, 0, P.bodyRZ);
    actor.head.rotation.set(headRX, headRY, P.headRZ);
    actor.arms.left.shoulder.rotation.set(lsx, 0, lsz);
    actor.arms.right.shoulder.rotation.set(rsx, 0, rsz);
    actor.arms.left.elbow.rotation.x = lex;
    actor.arms.right.elbow.rotation.x = rex;
    /* 呼吸：胸腔微缩放 */
    const br = 1 + breathe * 0.016;
    actor.torsoMesh.scale.set(1.08 * br * squashXZ, squashY, 0.88 * br * squashXZ);
    /* 眨眼（随机间隔）+ 视线 */
    if (t > actor.nextBlink) {
      actor.blinkUntil = t + 0.13;
      actor.nextBlink = t + 2.1 + Math.random() * 3.2;
    }
    const eyeScale = state === "offline" ? 0.1
      : t < actor.blinkUntil ? 0.12 : 1;
    actor.eyes.forEach((eye, i) => {
      eye.scale.y += (eyeScale - eye.scale.y) * Math.min(1, dt * 26);
      eye.position.x = (i ? 0.083 : -0.083) + P.gazeX;
      eye.position.y = 0.04 + P.gazeY;
    });
    /* 眉毛缓动 */
    const browK = Math.min(1, dt * 8);
    actor.brows.forEach((brow, i) => {
      const target = Math.PI / 2 + (i ? 1 : -1) * (0.12 + (actor.browTarget || 0));
      brow.rotation.z += (target - brow.rotation.z) * browK;
    });
    /* 状态光晕脉冲 + 图标浮动 */
    const pulse = state === "busy" ? 0.42 + Math.sin(t * 3.6 + p) * 0.14
      : state === "attention" ? 0.55 + Math.sin(t * 5.5 + p) * 0.22
      : state === "celebrate" ? 0.6
      : state === "offline" ? 0.16 : 0.3;
    actor.glowMat.opacity = pulse;
    actor.ringMat.opacity = this.focusActor === actor ? 0.95 : pulse + 0.18;
    if (actor.bang.visible) {
      actor.bang.position.y = 1.96 + Math.sin(t * 4.2 + p) * 0.045;
      actor.bang.scale.setScalar(0.34 + Math.sin(t * 4.2 + p) * 0.02);
    }
    if (actor.zzz.visible) {
      actor.zzz.position.y = 1.94 + Math.sin(t * 1.1 + p) * 0.05;
      actor.zzz.material.opacity = 0.65 + Math.sin(t * 1.1 + p) * 0.25;
    }
    if (actor.sparkles.visible) {
      actor.sparkleSprites.forEach((sp, i) => {
        const a = t * 2.4 + i * 1.047 + p;
        const rise = (t * 0.55 + i * 0.17) % 1;
        sp.position.set(Math.cos(a) * 0.42, rise * 0.55, Math.sin(a) * 0.3);
        sp.material.opacity = Math.sin(rise * Math.PI) * 0.95;
        sp.scale.setScalar(0.11 + Math.sin(rise * Math.PI) * 0.09);
      });
    }
  }

  _loop() {
    requestAnimationFrame(this._loop);
    if (!this.enabled || !this.active || document.hidden) return;
    const nowMs = performance.now();
    const interacting = this.pointers.size > 0 ||
      nowMs - this.lastInteract < 250;
    const camMoving = Math.abs(this.targetAzimuth - this.azimuth) > 0.003 ||
      Math.abs(this.targetPolar - this.polar) > 0.002 ||
      Math.abs(this.targetDistance - this.distance) > 0.01 ||
      !!this._themeAnim || this.packets.length > 0;
    const frameMs = (interacting || camMoving) ? 16.7 : 33.3;
    if (this.motion && this._lastRender &&
        nowMs - this._lastRender < frameMs) return;
    const dt = this._lastRender
      ? Math.min((nowMs - this._lastRender) / 1000, 0.1) : 0.033;
    this._lastRender = nowMs;
    const t = (nowMs - this.startedAt) / 1000;
    /* 主题渐变（400ms）+ 中点换窗外/地毯纹理 */
    if (this._themeAnim) {
      const k = clamp((nowMs - this._themeAnim.start) / this._themeAnim.dur, 0, 1);
      this._themeAnim.apply(k * k * (3 - 2 * k));
      if (k >= 1) this._themeAnim = null;
      this.dirty = true;
    }
    if (this._pendingTexSwap && nowMs >= this._pendingTexSwap.at) {
      this._pendingTexSwap.swap();
      this._pendingTexSwap = null;
      this.dirty = true;
    }
    /* 相机平滑 + 空闲极轻巡游（有边界；选中/减少动态时关闭） */
    if (this.motion && !this.focusActor &&
        nowMs - this.lastInteract > 6000) {
      if (this._patrolCenter == null) {
        this._patrolCenter = this.targetAzimuth;
        this._patrolStart = nowMs;
      }
      this.targetAzimuth = clamp(this._patrolCenter +
        Math.sin((nowMs - this._patrolStart) / 1000 * 0.07) * 0.05,
        -0.75, 1.15);
    }
    const k = this.motion ? 1 - Math.exp(-dt * 4.2) : 1;
    this.azimuth += (this.targetAzimuth - this.azimuth) * k;
    this.polar += (this.targetPolar - this.polar) * k;
    this.distance += (this.targetDistance - this.distance) * k;
    const wantTarget = this.focusActor
      ? this.focusActor.deskPos.clone().add(new THREE.Vector3(0, 0.55, 0))
      : this.baseTarget;
    this.camTarget.lerp(wantTarget, k);
    this.camera.position.set(
      this.camTarget.x + this.distance * Math.sin(this.polar) * Math.sin(this.azimuth),
      this.camTarget.y + this.distance * Math.cos(this.polar),
      this.camTarget.z + this.distance * Math.sin(this.polar) * Math.cos(this.azimuth));
    this.camera.lookAt(this.camTarget);
    if (this.clockHands) {
      const now = new Date();
      const sec = now.getSeconds() + now.getMilliseconds() / 1000;
      this.clockHands.second.rotation.z = -(sec / 60) * Math.PI * 2;
      this.clockHands.minute.rotation.z =
        -((now.getMinutes() + sec / 60) / 60) * Math.PI * 2;
      this.clockHands.hour.rotation.z =
        -(((now.getHours() % 12) + now.getMinutes() / 60) / 12) * Math.PI * 2;
    }
    /* 任务交接光点（弧线传递） */
    if (this.packets.length) {
      this.packets = this.packets.filter((pk) => {
        const f = (nowMs - pk.start) / pk.dur;
        if (f >= 1) {
          this.roomGroup.remove(pk.group);
          pk.group.traverse((o) => {
            if (o.material && !o.material.userData.shared) o.material.dispose();
          });
          return false;
        }
        const e = f * f * (3 - 2 * f);
        pk.group.position.lerpVectors(pk.from, pk.to, e);
        pk.group.position.y += Math.sin(f * Math.PI) * 1.05;
        pk.group.rotation.y = Math.sin(f * Math.PI) * 0.7;
        pk.group.scale.setScalar(0.6 + Math.sin(f * Math.PI) * 0.55);
        return true;
      });
      this.dirty = true;
    }
    if (this.motion) {
      this.actors.forEach((a) => {
        this._animateActor(a, t, dt);
        /* 屏幕动画节流重绘：busy 约 2.2fps；idle 时钟每分钟。
           岗位>4 主屏为静态大色块，不再周期重绘（状态变化时仍即时重绘） */
        if (this.roles.length > 4) {
          /* 降级静态屏，跳过周期重绘 */
        } else if (a.state === "busy" && t - a.lastScreen > 0.45 && a.roleData) {
          this._paintScreens(a, a.roleData, t);
        } else if (a.state === "idle" && a.roleData) {
          const minute = new Date().getMinutes();
          if (a._screenMinute !== minute) {
            a._screenMinute = minute;
            this._paintScreens(a, a.roleData, t);
          }
        } else if (a.state === "queued" && t - a.lastScreen > 0.6 && a.roleData) {
          this._paintScreens(a, a.roleData, t);
        }
      });
    } else if (this.dirty) {
      /* 减少动态：摆出与真实状态对应的静态姿态，只渲染一帧 */
      this.actors.forEach((a) => this._animateActor(a, 1.2, 1));
    }
    if (this.motion || this.dirty) {
      this.renderer.render(this.scene, this.camera);
      this._placeChips();
      this.dirty = false;
    }
  }

  _placeChips() {
    const w = this.container.clientWidth, h = this.container.clientHeight;
    const v = new THREE.Vector3();
    const placed = [];
    this.actors.forEach((actor) => {
      if (!actor.chip) return;
      v.copy(actor.worldPos).project(this.camera);
      if (v.z > 1 || v.x < -1.05 || v.x > 1.05 || v.y < -1.05 || v.y > 1.05) {
        actor.chip.style.display = "none";
        return;
      }
      actor.chip.style.display = "";
      if (!actor.chipW) { // 缓存尺寸，避免每帧 layout thrash
        actor.chipW = actor.chip.offsetWidth || 150;
        actor.chipH = actor.chip.offsetHeight || 44;
      }
      const cx = (v.x * 0.5 + 0.5) * w;
      const half = Math.min(actor.chipW / 2, w / 2);
      const left = Math.max(half + 4, Math.min(w - half - 4, cx));
      let top = (-v.y * 0.5 + 0.5) * h;
      const cw = actor.chipW, ch = actor.chipH;
      for (let iter = 0; iter < 6; iter++) { // 碰撞避让逐级上移
        const hit = placed.some((r) =>
          Math.abs(r.left - left) < (r.w + cw) / 2 + 4 &&
          Math.abs(r.top - top) < (r.h + ch) / 2 + 2);
        if (!hit) break;
        top -= ch + 6;
      }
      top = Math.max(ch / 2 + 4, top);
      actor.chip.style.left = left + "px";
      actor.chip.style.top = top + "px";
      placed.push({ left, top, w: cw, h: ch });
    });
  }

  snapshotState() {
    return { roles: this.actors.length,
             states: this.actors.map((a) => a.state),
             theme: this.theme,
             lights: {
               bg: "#" + this.scene.background.getHexString(),
               hemiInt: Math.round(this.hemi.intensity * 100) / 100,
               sunInt: Math.round(this.sun.intensity * 100) / 100,
               pendantInt: this.pendantLights.length
                 ? Math.round(this.pendantLights[0].intensity * 100) / 100 : 0,
               exposure: this.renderer.toneMappingExposure,
             },
             distance: Math.round(this.distance * 10) / 10,
             drawCalls: this.renderer.info.render.calls,
             triangles: this.renderer.info.render.triangles };
  }
}

window.MLAOffice = {
  create(container, labelLayer, onError) {
    return new Office3D(container, labelLayer, onError);
  },
  STATE_TEXT,
  THEMES: Object.keys(THEMES),
};
