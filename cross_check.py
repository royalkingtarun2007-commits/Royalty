"""
cross_check.py - a second model fact-checks an answer against the data it was based on.

The reviewer is always from a DIFFERENT model family than the model that wrote the answer.
It only flags problems. It never rewrites or changes the answer, and it never runs tools.
Used by main.py for market reports, job searches and web research (turn off with /check off,
or CROSS_CHECK=off in .env).
"""
import re
import json

import router

REVIEW_SYSTEM = (
    "You are a strict fact-checker. You get a USER QUESTION, DATA (tool results the answer was based on) "
    "and a DRAFT ANSWER. Judge the draft ONLY against the DATA, not against outside knowledge. "
    "Flag: numbers or facts in the draft that are not in the data or differ from it; job listings, links, "
    "salaries or company claims that are not in the data; market statements made as certain "
    "(will, guaranteed, definitely) instead of scenarios; and conclusions the data does not support. "
    "The DATA may be cut short, so do not flag something merely for being missing. "
    "Reply with ONLY this JSON and nothing else: "
    '{"ok": true or false, "issues": ["short issue", ...]}. '
    "At most 4 issues, each under 25 words. If there is no real problem, use ok true and an empty list."
)


def _parse(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.M).strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
    except Exception:
        return None
    if not isinstance(obj, dict) or "ok" not in obj:
        return None
    issues = obj.get("issues") or []
    if not isinstance(issues, list):
        issues = [issues]
    issues = [str(i).strip()[:200] for i in issues if str(i).strip()][:4]
    return {"ok": bool(obj["ok"]) and not issues, "issues": issues}


def check(question, data, answer, answered_by, max_data_chars=7000):
    """Returns {"status": "ok", "reviewer", "ok", "issues"} or {"status": "skipped", "reason"}."""
    family = router.family_of(answered_by)
    user = (f"USER QUESTION:\n{str(question)[:500]}\n\n"
            f"DATA (tool results, may be cut short):\n{str(data)[:max_data_chars]}\n\n"
            f"DRAFT ANSWER:\n{str(answer)[:3000]}")
    try:
        res = router.chat([{"role": "system", "content": REVIEW_SYSTEM},
                           {"role": "user", "content": user}],
                          task="review", max_tokens=400,
                          exclude_families=[family] if family else (),
                          exclude_providers=[answered_by])
    except RuntimeError as e:
        return {"status": "skipped", "reason": str(e)[:200]}
    parsed = _parse(res["message"].get("content"))
    if parsed is None:
        return {"status": "skipped", "reviewer": res["provider"],
                "reason": "reviewer did not return usable JSON"}
    return {"status": "ok", "reviewer": res["provider"], **parsed}