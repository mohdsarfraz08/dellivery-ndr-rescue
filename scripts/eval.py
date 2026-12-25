from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

SAMPLES = Path("sample_docs/sample_conversations.jsonl")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--predictions", type=Path)
    args = parser.parse_args()

    predictions: dict[str, str] = {}
    if args.predictions:
        with args.predictions.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                predictions[str(row["conversation_id"])] = str(row["action"])

    action_counts: Counter[str] = Counter()
    action_correct: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    compared = 0
    with SAMPLES.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            sample = json.loads(line)
            gold_action = str(sample.get("gold", {}).get("action", "unknown"))
            action_counts[gold_action] += 1
            language_counts[str(sample.get("language", "unknown"))] += 1
            conversation_id = str(sample["conversation_id"])
            if conversation_id in predictions:
                compared += 1
                if predictions[conversation_id] == gold_action:
                    action_correct[gold_action] += 1
    print("Action accuracy:")
    for action, count in sorted(action_counts.items()):
        if compared:
            print(f"{action}: {action_correct[action]}/{count}")
        else:
            print(f"{action}: 0/{count} (no predictions supplied)")
    if compared:
        total_correct = sum(action_correct.values())
        print(f"Overall: {total_correct}/{compared} ({total_correct / compared:.1%})")
    print("Language counts:")
    for language, count in sorted(language_counts.items()):
        print(f"{language}: {count}")


if __name__ == "__main__":
    main()
