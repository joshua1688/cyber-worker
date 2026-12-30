"""语音播报的合成进程：voice_service 用 python -I 启动它，只认组件里带的那份程序包，不和软件自己的包混用。

参数：程序包文件夹、模型文件夹。
一行一个请求 {"lines": [{"text", "preset"}]}，
回一行 {"wav": base64} 或 {"error"}；模型加载好先回 {"ready": true}。
边合成边给：{"line": {"text", "preset"}} 回好几行 {"pcm": base64（16 位）, "rate"}，最后 {"end": true}；
中途来一行 {"stop": true} 就不再往下合成。
"""
import base64
import io
import json
import os
import queue
import sys
import threading
import wave

SLOWEST = 0.42   # 秒 / 字：超过这个说明没停住，后面是杂音，换一次重来
SPARE = 1.6      # 秒：停顿、叹气这些
TRIES = 3
PROMPT = "Please generate speech based on the following description.\n"  # 和模型包里整句合成用的一样
QUIET = 0.01     # 比这小的算没声音
EDGE = 0.06      # 秒：头尾留一点，不切到字
PUFF = 0.24      # 秒：边合成边给时，每攒这么多给一次；第一次攒到 FIRST 就给
FIRST = 0.08
FADE = 0.02      # 秒：没停住被截断时淡出，不「咔」一声


def main() -> None:
    runtime, model_dir = sys.argv[1:3]
    sys.path.insert(0, runtime)
    os.environ["HF_HUB_OFFLINE"] = "1"
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # 库里打印的字不混进回答

    def reply(row: dict) -> None:
        out.write(json.dumps(row) + "\n")
        out.flush()

    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.models.bailingmm.bailingmm import _add_period, ming3_instruction
    from mlx_audio.tts.utils import load_model
    model = load_model(model_dir)

    def one(text: str, preset: str) -> tuple:
        most, best, rate = len(text) * SLOWEST + SPARE, np.zeros(0), 44100
        for seed in range(TRIES):
            mx.random.seed(7 + seed)
            parts = list(model.generate(text=text, voice=preset, lang_code="zh"))
            rate = parts[0].sample_rate
            got = np.concatenate([np.array(p.audio).reshape(-1) for p in parts])
            if not len(best) or len(got) < len(best):
                best = got
            if len(got) <= most * rate:
                break
        best = best[:int(most * rate)]
        loud = np.flatnonzero(np.abs(best) > QUIET)
        if len(loud):  # 头尾的空白去掉
            best = best[max(0, loud[0] - int(EDGE * rate)):loud[-1] + int(EDGE * rate)]
        return best, rate

    def speak(lines: list) -> bytes:
        parts, rate = [], 44100
        for x in lines:
            sound, rate = one(x["text"], x["preset"])
            parts.append(sound)
        whole = np.concatenate(parts)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((np.clip(whole, -1, 1) * 32767).astype("<i2").tobytes())
        mx.clear_cache()
        return buf.getvalue()

    def flow(text: str, preset: str):
        """一小块一小块地合成：语言模型出一帧就解码一帧，不等整句。和整句一次解码的波形几乎一样（相关度 0.9998）。"""
        mx.random.seed(7)
        most = len(text) * SLOWEST + SPARE
        state, cache, made = (None, None, None), None, 0.0
        for z, last in model.sample(prompt=PROMPT, text=_add_period(text), instruction=ming3_instruction(ip=preset),
                                    max_decode_steps=1000, spk_emb=model._speaker_embeddings(None, True)):
            wave_, state, cache = model.audio.decode(z, past_key_values=cache, use_cache=True, stream_state=state,
                                                     last_chunk=last)
            piece = np.array(wave_).reshape(-1)
            made += len(piece) / model.sample_rate
            over = made > most
            if over and not last and len(piece):  # 说完了还没停住：后面是杂音
                n = min(len(piece), int(FADE * model.sample_rate))
                piece = np.concatenate([piece[:n] * np.linspace(1, 0, n)])
            yield piece
            if over:
                return

    def stream(line: dict) -> None:
        rate = model.sample_rate
        edge, held, begun, need = int(EDGE * rate), np.zeros(0, np.float32), False, FIRST

        def give(x) -> None:
            reply({"pcm": base64.b64encode((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()).decode(), "rate": rate})

        for piece in flow(line["text"], line["preset"]):
            if not asked.empty():  # 被打断：后面的不要了（停的那一行由主循环收走）
                break
            held = np.concatenate([held, piece])
            if not begun:  # 开头约四分之一秒是空白：去掉，早点出声
                loud = np.flatnonzero(np.abs(held) > QUIET)
                if not len(loud):
                    held = held[-edge:]
                    continue
                held, begun = held[max(0, loud[0] - edge):], True
            if len(held) >= need * rate:
                give(held)
                held, need = held[:0], PUFF
        else:
            loud = np.flatnonzero(np.abs(held) > QUIET)
            if begun and len(loud):
                give(held[:loud[-1] + edge])
        mx.clear_cache()

    asked: queue.Queue = queue.Queue()

    def listen() -> None:
        for row in sys.stdin:
            asked.put(row)
        asked.put(None)

    threading.Thread(target=listen, daemon=True).start()
    reply({"ready": True})
    while (line := asked.get()) is not None:
        try:
            ask = json.loads(line)
            if ask.get("stop"):
                continue
            if "line" in ask:
                stream(ask["line"])
                reply({"end": True})
                continue
            reply({"wav": base64.b64encode(speak(ask["lines"])).decode()})
        except Exception as e:  # noqa: BLE001 —— 这一句没成，下一句照样念
            reply({"error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
