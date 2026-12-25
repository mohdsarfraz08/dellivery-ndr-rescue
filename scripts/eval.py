from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

SAMPLES = Path("sample_docs/sample_conversations.jsonl")


def main() -> None:
    action_counts: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    with SAMPLES.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            sample = json.loads(line)
            action_counts[str(sample.get("expected_action", "unknown"))] += 1
            language_counts[str(sample.get("language", "unknown"))] += 1
    print("Action accuracy by sample count:")
    for action, count in sorted(action_counts.items()):
        print(f"{action}: {count}")
    print("Language counts:")
    for language, count in sorted(language_counts.items()):
        print(f"{language}: {count}")


if __name__ == "__main__":
    main()
