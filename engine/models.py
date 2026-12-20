"""Ask any chat model to sort a request into Cutnote's note form.

Works with Ollama and with any server that speaks the OpenAI chat format, such as
LM Studio, llama.cpp, vLLM, OpenRouter or a hosted API, on this computer or another.
Only the typed request and a few facts about the selection are sent: no video, audio,
images or file paths. The model picks options; Cutnote writes the note.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from . import actions

KINDS = {"ollama": "Ollama", "openai": "OpenAI-compatible"}
DEFAULT = dict(kind="ollama", url="http://127.0.0.1:11434", model="", key="")
TIMEOUT = 120


def clean(settings):
    """Validate saved connection settings. An empty model means no model is used."""
    out = {**DEFAULT, **{k: str(v).strip() for k, v in (settings or {}).items() if k in DEFAULT}}
    if out["kind"] not in KINDS:
        raise ValueError("Choose Ollama or an OpenAI-compatible server.")
    url = urllib.parse.urlsplit(out["url"])
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("Enter an address such as http://192.168.1.20:11434.")
    out["url"] = out["url"].rstrip("/")
    out["model"] = out["model"][:200]
    out["key"] = out["key"][:400]
    return out


def _post(url, body, key="", timeout=TIMEOUT):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _get(url, key="", timeout=8):
    headers = {"Authorization": "Bearer " + key} if key else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _reach(settings, action):
    """Turn network failures into one clear message."""
    try:
        return action()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403):
            raise ValueError("The model server refused the key. Check it in Model settings.") from exc
        if exc.code == 404:
            raise ValueError(f"The server has no model named “{settings['model']}”, or the address is wrong.") from exc
        raise ValueError(f"The model server returned {exc.code}. {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(
            f"Could not reach {settings['url']}. Check the address, that the model server is running, "
            "and that it accepts connections from this computer."
        ) from exc


def models(settings):
    """List model names so people can pick instead of typing."""
    s = clean(settings)
    if s["kind"] == "ollama":
        data = _reach(s, lambda: _get(s["url"] + "/api/tags"))
        return sorted(m["name"] for m in data.get("models", []))
    data = _reach(s, lambda: _get(s["url"] + "/models", s["key"]))
    return sorted(m["id"] for m in data.get("data", []))


def messages(facts, styles):
    """The whole conversation a model sees. Short, so it is cheap and fits small contexts."""
    return [
        {"role": "system", "content": actions.BRIEF + "\nCreator style names: " + ", ".join(styles)},
        {"role": "user", "content": facts[:6000]},
    ]


def handoff(facts, styles):
    """A paste-ready prompt for Claude, ChatGPT or any chat assistant, on any device."""
    brief, user = messages(facts, styles)
    return brief["content"] + "\n\n" + user["content"] + "\n\nReply with the JSON only."


def _chat(s, convo, form):
    if s["kind"] == "ollama":
        body = {"model": s["model"], "messages": convo, "stream": False, "options": {"temperature": 0}}
        if form:
            body["format"] = actions.SCHEMA
        return _post(s["url"] + "/api/chat", body)["message"]["content"]
    body = {"model": s["model"], "messages": convo, "temperature": 0}
    if form:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "cutnote_steps", "schema": actions.SCHEMA},
        }
    data = _post(s["url"] + "/chat/completions", body, s["key"])
    return data["choices"][0]["message"]["content"] or ""


def ask(settings, facts, styles):
    """Return tidy steps. Retries once, and only when the first answer was unusable."""
    s = clean(settings)
    if not s["model"]:
        raise actions.Unclear("Choose a model in AI settings, or use Copy for any AI.")
    convo = messages(facts, styles)

    def first():
        try:
            return _chat(s, convo, True)
        except urllib.error.HTTPError as exc:
            # Some servers do not support a response form. Ask in plain JSON instead.
            if exc.code in (400, 422, 501):
                return _chat(s, convo, False)
            raise

    reply = _reach(s, first)
    try:
        return actions.read_answer(reply)
    except actions.Question:
        raise
    except actions.Unclear as problem:
        retry = convo + [
            {"role": "assistant", "content": reply[:1500]},
            {"role": "user", "content": f"That could not be used ({problem}). Reply with JSON only, "
                                        "using only the listed options, like the examples."},
        ]
        return actions.read_answer(_reach(s, lambda: _chat(s, retry, False)))
