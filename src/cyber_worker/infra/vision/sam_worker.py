"""SAM 3 的后台进程：python -m cyber_worker.infra.vision.sam_worker 模型目录
加载一次后一直备着。标准输入每行一个请求，标准输出回一行 "@sam {...}"。标准输入关了就退出。
- {"image": png 路径, "box": [左, 上, 右, 下], "out": npy 路径}：抠框里那一个，轮廓写进 npy（bool）。
- {"image": png 路径, "phrase": 英文短语, "out": npz 路径}：找出每一个，轮廓（按位压缩）和把握写进 npz。
  按词找的模型第一次用到才加载（和按框抠的是同一份权重文件，两个模型各占一份内存）。
PyTorch 只在这个进程里用：studio 进程不加载它。
"""
from __future__ import annotations

import json
import sys

import numpy as np

MARK = "@sam "
FIND_THRESHOLD = 0.3  # 按词找：低于这个把握的不回（太低的多是背景里的杂碎）


def _say(obj: dict) -> None:
    sys.stdout.write(MARK + json.dumps(obj) + "\n")
    sys.stdout.flush()


def main(model_dir: str) -> None:
    import torch
    from PIL import Image
    from transformers import Sam3Model, Sam3Processor, Sam3TrackerModel, Sam3TrackerProcessor

    if torch.backends.mps.is_available():
        dev, dt = "mps", torch.float16
    elif torch.cuda.is_available():
        dev, dt = "cuda", torch.float16
    else:
        dev, dt = "cpu", torch.float32
    model = Sam3TrackerModel.from_pretrained(model_dir, torch_dtype=dt).to(dev).eval()  # type: ignore[arg-type]
    proc = Sam3TrackerProcessor.from_pretrained(model_dir)
    finder: list = []  # 按词找的模型：用到才加载

    def find_all(img, phrase: str, out: str) -> dict:
        if not finder:
            finder.extend((Sam3Model.from_pretrained(model_dir, torch_dtype=dt).to(dev).eval(),  # type: ignore[arg-type]
                           Sam3Processor.from_pretrained(model_dir)))
        fm, fp = finder
        with torch.inference_mode():
            px = fp(images=img, text=phrase, return_tensors="pt").to(dev)
            o = fm(pixel_values=px.pixel_values.to(dt), input_ids=px.input_ids, attention_mask=px.attention_mask)
            r = fp.post_process_instance_segmentation(o, threshold=FIND_THRESHOLD, mask_threshold=0.5,
                                                      target_sizes=px.get("original_sizes").tolist())[0]
        ms = np.stack([m.cpu().numpy().astype(bool) for m in r["masks"]]) if len(r["masks"]) \
            else np.zeros((0, img.height, img.width), bool)
        np.savez(out, masks=np.packbits(ms, axis=-1), shape=np.array(ms.shape),
                 scores=np.array([float(s) for s in r["scores"]]))
        return {"n": int(ms.shape[0])}

    _say({"ready": dev})
    for line in sys.stdin:
        try:
            req = json.loads(line)
            img = Image.open(req["image"]).convert("RGB")
            if "phrase" in req:
                _say(find_all(img, str(req["phrase"]), req["out"]))
                continue
            with torch.inference_mode():
                inp = proc(images=img, input_boxes=[[list(map(float, req["box"]))]], return_tensors="pt").to(dev)
                out = model(pixel_values=inp["pixel_values"].to(dt), input_boxes=inp["input_boxes"].to(dt),
                            multimask_output=True)
                masks = proc.post_process_masks(out.pred_masks.float().cpu(), inp["original_sizes"])[0][0].numpy() > 0.5
                scores = out.iou_scores[0, 0].float().cpu().numpy()
            # 三种粗细（局部、主体、整体）里取最大的：叶子、果柄、车尾这些连着的部分也算它的
            k = int(masks.reshape(len(masks), -1).sum(1).argmax())
            np.save(req["out"], masks[k])
            _say({"score": float(scores[k])})
        except Exception as e:  # noqa: BLE001  一张图出错不能让整个进程退出
            _say({"error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main(sys.argv[1])
