"""ovos-stt-plugin-whisper-browser: Whisper speech recognition on the device itself.

On a device, ovos-stt-plugin-fasterwhisper or -whispercpp run Whisper
with native code, which cannot be installed in Pyodide. This plugin hands
the recording to the host page's Whisper engine instead (in Emkay:
web/whisper.js, transformers.js on onnxruntime-web, in the same Web Worker
as OVOS) and gets the text back. The audio never leaves the device; only
the model is downloaded, once, the first time it is used.

Chosen like any STT plugin (`stt.module`). The model follows the language,
as ovos-tts-plugin-piper's voice does: MODELS has the best one that runs in
a browser for each language that has its own, and every other language
gets the multilingual DEFAULT_MODEL. A language's own model may be another
kind than Whisper (Danish: a wav2vec2 model); the host runs any speech
recognition model transformers.js runs. Config:

- `model`: one model (Hugging Face, ONNX for transformers.js) for every
  language, instead of MODELS.
- `light`: a device with little memory; a language with a light model
  (LIGHT_MODELS) uses that one instead. The host decides (Emkay: from the
  device's memory), and the user can change it.

Until the model has downloaded, the plugin raises, and the host uses
`stt.fallback_module` meanwhile (Emkay does, as ovos-dinkum-listener does).

A host provides, as a global the worker's Python can reach (`js`):

    emkayWhisper.ready(model) -> Promise<bool>      starts loading; true once loaded
    emkayWhisper.transcribe(pcm16, rate, lang, model) -> Promise<str>
"""
from ovos_plugin_manager.templates.stt import STT
from ovos_utils import classproperty

PLUGIN = "ovos-stt-plugin-whisper-browser"
#: multilingual; for the languages not in MODELS (~140 MB)
DEFAULT_MODEL = "onnx-community/whisper-base"

#: a language's own model where one does better than the multilingual one.
#: English: OpenAI's English-only Whisper, better and faster at the same size.
#: Danish: Røst (CoRal), a wav2vec2 model trained on Danish speech; Whisper
#: base gets about two words in three wrong in Danish, Røst about one in five,
#: and it is faster. Why and how it was chosen, and how to add a language:
#: https://github.com/emkay-voice/stt-models
MODELS = {
    "en": "onnx-community/whisper-base.en",
    "da": "emkay-voice/roest-wav2vec2-315m-onnx",
}


#: a smaller model for devices with little memory, where a language's own
#: one is too big to open there. Danish: Røst (~320 MB) closed the tab on a
#: tablet with 4 GB; Alvenir's wav2vec2 base, trained on Danish (NST), is
#: ~95 MB and close to Røst on commands (stt-models, docs/danish.md).
LIGHT_MODELS = {
    "da": "emkay-voice/alvenir-wav2vec2-base-da-onnx",
}


def model_for(lang: str, light: bool = False) -> str:
    lang = (lang or "en").split("-")[0].lower()
    if light and lang in LIGHT_MODELS:
        return LIGHT_MODELS[lang]
    return MODELS.get(lang, DEFAULT_MODEL)

#: the languages Whisper was trained on (its tokenizer's language tokens)
LANGUAGES = {
    "af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs",
    "cy", "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu",
    "ha", "haw", "he", "hi", "hr", "ht", "hu", "hy", "id", "is", "it", "ja", "jw", "ka",
    "kk", "km", "kn", "ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml",
    "mn", "mr", "ms", "mt", "my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt",
    "ro", "ru", "sa", "sd", "si", "sk", "sl", "sn", "so", "sq", "sr", "su", "sv", "sw",
    "ta", "te", "tg", "th", "tk", "tl", "tr", "tt", "uk", "ur", "uz", "vi", "yi", "yo",
    "zh", "yue",
}
#: OVOS' code for a language where Whisper has another: Norwegian Bokmål (nb-NO)
#: is "no" to Whisper
WHISPER_CODE = {"nb": "no"}


class WhisperBrowserSTT(STT):
    """Whisper in the page's worker (Emkay: web/whisper.js)."""

    def __init__(self, config=None):
        super().__init__(config)
        self.model = self.config.get("model")   # None: by language (MODELS)

    def model_for(self, lang: str) -> str:
        """The model for an answer in ``lang`` – the language actually listened
        in, which can be another than the assistant's (a skill asking for the
        answer in English: request_lang). A model chosen in the settings is for
        the assistant's own language only; Røst, say, knows only Danish.

        On a device with little memory (``light``) the plugin only loads a model
        for the assistant's own language, or a language's light model: the big
        multilingual one never. It raises instead, and the host uses another
        way of listening if the user chose one (Emkay: the servers, or typing)."""
        own = (self.lang or "en").split("-")[0].lower()
        own = WHISPER_CODE.get(own, own)
        light = bool(self.config.get("light"))
        if lang == own and self.model:
            return self.model
        if light and lang != own and lang not in LIGHT_MODELS:
            raise RuntimeError(f"no model for {lang} on a device with little memory")
        return model_for(lang, light)

    def execute(self, audio, language=None):
        import js
        from pyodide.ffi import run_sync, to_js
        lang = (language or self.lang or "en").split("-")[0].lower()
        lang = WHISPER_CODE.get(lang, lang)
        if lang not in LANGUAGES:
            raise ValueError(f"Whisper does not know the language {language}")
        model = self.model_for(lang)
        if not run_sync(js.emkayWhisper.ready(model)) and not self.config.get("wait_for_download"):
            # loading now; the host's stt.fallback_module hears this one.
            # With "wait_for_download" (no network to fall back on, e.g.
            # Emkay's local only mode) transcribe() below waits for the model.
            raise RuntimeError(f"the Whisper model {model} is still downloading")
        pcm = audio.get_raw_data(convert_rate=None, convert_width=2)
        text = run_sync(js.emkayWhisper.transcribe(to_js(pcm), audio.sample_rate, lang, model))
        return str(text or "").strip()

    @classproperty
    def available_languages(cls) -> set:
        return set(LANGUAGES) | set(WHISPER_CODE)
