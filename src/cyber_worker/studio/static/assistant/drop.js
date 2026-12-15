// 把程序图标拖进直播窗：开着的借过来，没开的打开
import { live } from "./dom.js";
// 把程序图标拖进直播窗：松手就请助手在它的虚拟显示器上打开这个程序（跟说「在直播窗里打开 X」一样走一遍）。
// 拖着的时候浏览器还不给文件名，松手才知道是哪个；不是程序（图片、文档）就说一声
const PROGRAM = /\.(app|exe|lnk|desktop)$/i;
const dropLayer = live.querySelector(".lv-drop");
const dragsFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
for (const kind of ["dragenter", "dragover"]) {
  live.addEventListener(kind, (e) => {
    if (!dragsFiles(e)) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "copy";
    dropLayer.hidden = false;
  });
}
live.addEventListener("dragleave", (e) => { if (!live.contains(e.relatedTarget)) dropLayer.hidden = true; });
live.addEventListener("drop", (e) => {
  if (!dragsFiles(e)) return;
  e.preventDefault();
  e.stopPropagation();  // 别让页面上「拖文件进来导入」之类的也接到
  dropLayer.hidden = true;
  const name = e.dataTransfer.files[0]?.name || "";
  if (!PROGRAM.test(name)) { toast("这里只能拖程序进来", "info"); return; }
  window.Assistant.say(`把「${name.replace(PROGRAM, "")}」搬进直播窗`);  // 开着的就借过来，没开就在直播窗里打开
});
