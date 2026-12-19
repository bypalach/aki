"""Alternative sources of identical bytes. No remote code, metadata or hashes."""

VOSK = "https://huggingface.co/super-boy/vosk-models/resolve/18e6f9301a85eeb82377d922bbc3983a062401c4/"
GIGA_REV = "963201ca6ea635f0c37efa8b1d1ab62f9b47cdb1"
MIRRORS = {
    "Речь RU": VOSK + "vosk-model-small-ru-0.22.zip",
    "Диктор Vosk": VOSK + "vosk-model-spk-0.4.zip",
    "Диктор": "https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/7829dca2f727a909e19d85983779c16db91a8f98/wespeaker_en_voxceleb_resnet34.onnx",
    "Silero TTS": "https://huggingface.co/Derur/silero-models/resolve/bd886ce56f4e686b7b7d88c197454f042c5bf556/tts/ru/ru_v4/v4_ru.pt",
    "Silero VAD": "https://cdn.jsdelivr.net/gh/snakers4/silero-vad@57053ec6ef95ab4704d380e3ff5b98c2f093586c/src/silero_vad/data/silero_vad.onnx",
}
MODELSCOPE = {
    "Qwen3 1.7B": "dc80e1956e7551cd4aa5309c914e767b69188639",
    "Qwen3 4B": "8cca206c792af04f8d452368bd30b43ec18007f1",
    "Qwen3 8B": "c38f9307f3d23c914614557de83d66c0104f942c",
    "Qwen2.5-VL 7B": "524b9760a7882deab2e61d84356f81d500bfe122",
    "Проектор VL": "524b9760a7882deab2e61d84356f81d500bfe122",
}


def urls_for(key, model):
    if key in MODELSCOPE:
        repo = model.url.removeprefix("https://huggingface.co/").split("/resolve/")[0]
        mirror = f"https://modelscope.cn/models/{repo}/resolve/{MODELSCOPE[key]}/{model.file}"
    else:
        mirror = MIRRORS.get(key)
    return (model.url, mirror) if mirror else (model.url,)
