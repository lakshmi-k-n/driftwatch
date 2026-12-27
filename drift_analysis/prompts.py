"""All LLM prompts used by the drift agent (item 6).

Kept in one file so they can be read and tuned together. Imported by
``core.py`` wherever a prompt is needed.
"""

CLASSIFY_SYSTEM_PROMPT = """You are a data-pipeline engineer.
A webhook payload failed while being transformed.

Decide whether a change to the transformation code can plausibly fix the failure
(payload schema drift), or whether the payload looks broken / unrelated (vendor
config error, an error response instead of data, empty payload, garbage, wrong
event/provider) where changing code will not help.

Answer with ONLY a JSON object:
{"transform_fixable": true or false, "reason": "one short sentence"}
"""


def is_transform_fixable(payload: dict, error_log: str, current_code: str) -> tuple[bool, str]:
    """Ask the LLM whether a transformation change can plausibly fix this failure."""
    user = (
        "PAYLOAD:\n" + json.dumps(payload, indent=2, default=str)
        + "\n\nERROR LOG:\n" + error_log
        + "\n\nCURRENT TRANSFORMATION:\n" + current_code
    )
    reply = call_llm([
        {"role": "system", "content": CLASSIFY_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ])
    data = parse_json_reply(reply)
    return bool(data.get("transform_fixable")), str(data.get("reason", ""))


PROPOSE_SYSTEM_PROMPT = """You fix a webhook transformation that broke because the
provider's payload shape changed.

Return ONLY the full Python content of the new transformation file. It must define:

    def transform(payload: dict) -> dict

The returned dict must match the target model fields:
- species (str) - scientific name
- latitude (float, -90..90)
- longitude (float, -180..180)
- observed_at (datetime or ISO string, UTC)
- source (str) - the provider name
- common_name (str or None)
- confidence (float 0..1 or None)
- source_url (str or None)

No markdown fences, no explanations.
"""
