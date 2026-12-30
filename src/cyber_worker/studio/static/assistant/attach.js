// 发照片、文件给助手：传给电脑、写进那句话的附注（手机、电脑共用）；电脑上拖进助手窗、粘贴、点加号选，
// 先在输入框上方摆成小图，按发送和框里的字一起发。画你那边的气泡在 cards.js
import { start, syncSend } from "./composer.js";
import { el, esc, PHONE, S, SCENE } from "./core.js";
import { assist, input } from "./dom.js";
import { withQuote } from "./reply.js";

const MAX = 9;  // 一次最多带几个
const SHOWS = /^image\/(jpeg|png|webp|gif)$/;  // 浏览器自己能显示的；别的（iPhone 的 HEIC）传完用转好的那张

export function upload(file, onStep = () => {}) {
  return new Promise((ok, bad) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/assistant/attach?name=${encodeURIComponent(file.name || "照片.jpg")}`);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onStep(e.loaded / e.total); };
    x.onload = () => {
      let got = {};
      try { got = JSON.parse(x.responseText); } catch { /* 下面按没传成说 */ }
      if (x.status === 200) ok(got); else bad(new Error(got.detail || "没传过去，再试一次"));
    };
    x.onerror = () => bad(new Error("没传过去，看看电脑还连着没有"));
    x.send(file);
  });
}
// 传好的和框里的字拼成一句话发出去
export function sendWith(got) {
  const pics = got.filter((g) => g.image).map((g) => `附图：截图编号 ${g.image}`), docs = got.filter((g) => g.file).map((g) => `附件：${g.file}`);
  const said = input.value.trim() || (docs.length ? "看看这个文件" : "看看这张图");
  input.value = "";
  syncSend();
  start(withQuote(said) + (pics.length ? `（${pics.join("，")}）` : "") + (docs.length ? `（${docs.join("，")}）` : ""));
}

// ---------- 电脑上 ----------
const tray = el(`<div class="assist-tray" hidden></div>`);
let items = [];  // { node, done: 传好没有的 Promise, got }
let sending = false;

function changed() {
  tray.hidden = !items.length;
  S.attached = items.length;
  syncSend();
}
function drop(one) {
  items = items.filter((x) => x !== one);
  one.node.remove();
  URL.revokeObjectURL(one.url);
  changed();
}
function showStored(node, rel) {
  const img = new Image();
  img.alt = "";
  img.src = `/api/images/file/${rel.split("/").map(encodeURIComponent).join("/")}`;
  node.classList.remove("doc");
  node.querySelector(".icon").remove();
  node.querySelector("span").replaceWith(img);
}
function add(files) {
  const room = MAX - items.length;
  if (files.length > room) toast(`一次最多带 ${MAX} 个`, "info");
  for (const file of files.slice(0, room)) {
    const url = SHOWS.test(file.type) ? URL.createObjectURL(file) : "";
    const node = el(`<div class="at-one going${url ? "" : " doc"}">${url ? `<img alt="">` : `${icon("page")}<span>${esc(file.name)}</span>`}<button type="button" data-ui="close" aria-label="不带这个了">${icon("x")}</button></div>`);
    if (url) node.querySelector("img").src = url;
    const one = { node, url, got: null, name: file.name };
    node.querySelector("button").addEventListener("click", () => { drop(one); input.focus(); });
    one.done = upload(file, (p) => node.style.setProperty("--p", `${Math.round(p * 100)}%`)).then((got) => {
      one.got = got;
      node.classList.remove("going");
      if (got.image && !SHOWS.test(file.type)) showStored(node, got.image);
    }, (e) => { if (items.includes(one)) { drop(one); toast(e.message, true); } });
    items.push(one);
    tray.append(node);
  }
  changed();
  input.focus();
}
// 传好了还没发的，换页时带过去（resume.js）；还在传的带不走
export const attachedNow = () => items.filter((x) => x.got).map((x) => ({ got: x.got, name: x.name }));
export function attachAgain(list) {
  for (const { got, name } of list) {
    const node = el(`<div class="at-one doc">${icon("page")}<span>${esc(name)}</span><button type="button" data-ui="close" aria-label="不带这个了">${icon("x")}</button></div>`);
    const one = { node, url: "", got, name, done: Promise.resolve() };
    node.querySelector("button").addEventListener("click", () => { drop(one); input.focus(); });
    if (got.image) showStored(node, got.image);
    items.push(one);
    tray.append(node);
  }
  changed();
}
// 按发送：等都传完再发；有没传成的先不发，字和传好的都留着
export async function sendAttached() {
  if (sending) return;
  sending = true;
  const asked = items.length;
  await Promise.all(items.map((x) => x.done));
  sending = false;
  if (!items.length || items.length < asked || items.some((x) => !x.got)) return;
  const got = items.map((x) => x.got);
  for (const x of [...items]) drop(x);
  sendWith(got);
}

const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
if (!PHONE && !SCENE) {
  const plus = el(`<button class="assist-add" type="button" data-ui="open" title="发照片、文件（也可以直接拖进来或者粘贴）" aria-label="发照片、文件">${icon("plus")}</button>`);
  const form = assist.querySelector(".assist-form");
  form.prepend(plus);
  form.before(tray);
  plus.addEventListener("click", () => {
    const pick = document.createElement("input");
    pick.type = "file";
    pick.multiple = true;
    pick.addEventListener("change", () => add([...pick.files]));
    pick.click();
  });
  input.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length || e.clipboardData.getData("text/plain")) return;  // 从表格、文档里复制的字也带一张图：要的是字
    e.preventDefault();
    add(files);
  });
  const layer = el(`<div class="assist-drop" hidden><span>松手就放进来</span></div>`);
  assist.append(layer);
  for (const kind of ["dragenter", "dragover"]) {
    assist.addEventListener(kind, (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = "copy";
      layer.hidden = false;
    });
  }
  assist.addEventListener("dragleave", (e) => { if (!assist.contains(e.relatedTarget)) layer.hidden = true; });
  assist.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.stopPropagation();
    layer.hidden = true;
    // 文件夹没有内容可传
    const files = [...e.dataTransfer.items].filter((x) => x.kind === "file" && !x.webkitGetAsEntry?.()?.isDirectory).map((x) => x.getAsFile()).filter(Boolean);
    if (files.length) add(files); else toast("文件夹放不进来，选里面的文件", "info");
  });
  // 没对准、松在窗口外面：别让浏览器打开那张图，把页面顶掉
  for (const kind of ["dragover", "drop"]) {
    addEventListener(kind, (e) => {
      if (!hasFiles(e) || e.defaultPrevented) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "none";
    });
  }
}
