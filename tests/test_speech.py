"""How the page prepares text to be read aloud, and which voice it picks."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import get_args

import pytest

from farezy.server import Language
from farezy.speech import AZURE_VOICES

SPEECH = Path(__file__).parent.parent / "web" / "speech.js"
RUN_JS = """
import { readFileSync } from "node:fs";
const { voices, langs, texts } = JSON.parse(readFileSync(0));
Object.defineProperty(globalThis, "navigator", { value: { vendor: "" } });
globalThis.window = { speechSynthesis: { getVoices: () => voices } };
const { findVoice, pieces, speakable } = await import(process.argv[1]);
console.log(JSON.stringify({
  names: await Promise.all(langs.map(async (l) => (await findVoice(l))?.name ?? null)),
  texts: texts.map((t) => pieces(speakable(t))),
}));
"""

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")


def run(voices=(), langs=(), texts=()):
    done = subprocess.run(
        ["node", "--input-type=module", "-e", RUN_JS, SPEECH.as_uri()],
        input=json.dumps({"voices": voices, "langs": langs, "texts": texts}),
        capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_picks_the_best_voice_for_the_language():
    voices = [{"name": n, "lang": lang} for n, lang in (
        ("David", "en-US"), ("Heera", "en-IN"), ("Neerja Online (Natural)", "en-IN"), ("Telugu India", "te_IN"))]
    assert run(voices, ["en-IN", "te-IN", "hi-IN"])["names"] == ["Neerja Online (Natural)", "Telugu India", None]


def test_text_is_made_easy_to_read_out():
    long = "Leaves on Friday, " * 20
    amounts, reference, hindi, split = run([{"name": "x", "lang": "en"}], [], [
        "It costs **INR 13,500**. That saves Rs. 1,250.50 today.", "Your request is FZACD3467.",
        "यह ₹13,500 है। क्या मैं भेजूँ?", long])["texts"]
    assert amounts == ["It costs ₹13,500.", "That saves ₹1,250.50 today."]
    assert reference == ["Your request is F Z A C D 3 4 6 7."]
    assert hindi == ["यह ₹13,500 है।", "क्या मैं भेजूँ?"]
    assert all(len(p) <= 140 for p in split) and " ".join(split) == long.strip()


def test_page_and_server_know_the_same_languages():
    done = subprocess.run(
        ["node", "--input-type=module", "-e", """
const { LANGUAGES } = await import(process.argv[1]);
console.log(JSON.stringify(Object.fromEntries(Object.entries(LANGUAGES).map(([k, v]) => [k, Object.keys(v)]))));
""", (SPEECH.parent / "languages.js").as_uri()], capture_output=True, text=True, check=True)
    languages = json.loads(done.stdout)
    assert set(languages) == set(get_args(Language)) == set(AZURE_VOICES) == {f.stem for f in (SPEECH.parent / "greetings").iterdir()}
    assert len({tuple(keys) for keys in languages.values()}) == 1  # the same messages in each
