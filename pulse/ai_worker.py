"""Runs inside Pulse's own small Python environment (~/.local/share/pulse/ai-env), which holds the
official Anthropic SDK. Reads {"report": "..."} on stdin, prints {"ok", "text"} as JSON.
The key comes from the ANTHROPIC_API_KEY environment variable that Pulse passes in; it is never printed.
"""
import json
import sys

import anthropic

SYSTEM = (
    "You help a non-technical person fix their Linux Mint computer. Pulse, a local app, already ran offline checks; "
    "its findings are below. Reply in plain, friendly words, short. Structure: 1) What's going on (2-3 sentences). "
    "2) What to try, as numbered steps, safest first. Prefer buttons in Pulse (Fix it tab, Clean-up, Usage) and normal "
    "Mint settings over terminal commands. If a command is truly needed, give at most one per step, explain it, "
    "never suggest anything that deletes personal files, disables security, or pipes downloads into a shell, and "
    "say to make a Timeshift snapshot first for system changes. 3) When to get human help. "
    "If the checks found nothing, say so and suggest what to look at next."
)


def main():
    req = json.load(sys.stdin)
    client = anthropic.Anthropic(timeout=90.0)
    try:
        resp = client.beta.messages.create(
            model="claude-opus-5-5",
            max_tokens=4000,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": req["report"]}],
        )
    except anthropic.AuthenticationError:
        return print(json.dumps({"ok": False, "text": "The AI key wasn't accepted. Check it in Fix it → AI help."}))
    except anthropic.RateLimitError:
        return print(json.dumps({"ok": False, "text": "The AI is busy right now. Try again in a minute."}))
    except anthropic.APIConnectionError:
        return print(json.dumps({"ok": False, "text": "Couldn't reach the AI. It needs the internet; use the built-in fixes first."}))
    except anthropic.APIStatusError as e:
        return print(json.dumps({"ok": False, "text": f"The AI service answered with an error ({e.status_code})."}))
    if resp.stop_reason == "refusal":
        return print(json.dumps({"ok": False, "text": "The AI couldn't help with this one. Try describing it differently."}))
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    print(json.dumps({"ok": bool(text), "text": text or "No answer came back."}))


if __name__ == "__main__":
    main()
