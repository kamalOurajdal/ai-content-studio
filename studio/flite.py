"""Render a sentence and read word boundaries from the very same Flite utterance."""

import ctypes as ct
from ctypes.util import find_library
import json
import sys


def render(text, output):
    ptr, char, integer, scalar = ct.c_void_p, ct.c_char_p, ct.c_int, ct.c_float
    lib = ct.CDLL(find_library("flite") or "libflite.so.1")
    slt = ct.CDLL(find_library("flite_cmu_us_slt") or "libflite_cmu_us_slt.so.1")

    def bind(library, name, result, *args):
        fn = getattr(library, name)
        fn.restype, fn.argtypes = result, args
        return fn

    bind(lib, "flite_init", integer)()
    voice = bind(slt, "register_cmu_us_slt", ptr, char)(None)
    utterance = bind(lib, "flite_synth_text", ptr, char, ptr)(text.encode(), voice)
    if not utterance:
        raise ValueError("Flite could not synthesize this text")
    try:
        wave = bind(lib, "utt_wave", ptr, ptr)(utterance)
        if bind(lib, "cst_wave_save_riff", integer, ptr, char)(wave, str(output).encode()) < 0:
            raise OSError("Flite failed to write the narration")
        relation = bind(lib, "utt_relation", ptr, ptr, char)(utterance, b"Token")
        item = bind(lib, "relation_head", ptr, ptr)(relation)
        get = bind(lib, "ffeature_float", scalar, ptr, char)
        name = bind(lib, "item_feat_string", char, ptr, char)
        following = bind(lib, "item_next", ptr, ptr)
        words = []
        while item:
            start = get(item, b"daughter1.R:SylStructure.daughter1.daughter1.R:Segment.p.end")
            end = get(item, b"daughtern.R:SylStructure.daughtern.daughtern.end")
            if end > start:
                words.append(
                    {"text": name(item, b"name").decode(), "start": round(start, 4), "end": round(end, 4)}
                )
            item = following(item)
        return words
    finally:
        bind(lib, "delete_utterance", None, ptr)(utterance)


if __name__ == "__main__":
    print(json.dumps(render(sys.stdin.read(), sys.argv[1])))
