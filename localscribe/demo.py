"""Bundled, offline UI demonstration using the sample transcript from the workspace."""
from __future__ import annotations

from pathlib import Path

from .comparison import compare_transcript
from .exporters import export_comparison_xlsx, export_transcript_xlsx
from .models import Segment, Transcript


def create_demo(data_dir: Path) -> tuple[Transcript, object, str]:
    texts = [
        (1.0, 3.0, "This makes no sense."),
        (3.0, 8.0, "Firstly, the missing money went to your account, Major Kusanagi."),
        (8.0, 16.0, "Secondly, the bullet that you fired on the mobile landmine at the graveyard exactly matched the one that killed Lieutenant Colonel Mamuro."),
        (16.0, 20.0, "Seven days ago, a prostitute here in town was shot to death."),
        (20.0, 23.0, "The bullet matched the one that killed Mamuro."),
        (23.0, 29.0, "Mamuro had met with her and according to the other working girls, he was asking questions about one of her clients."),
        (29.0, 39.0, "Seven days ago, one of my fellow rangers was killed by a mobile landmine along with his family."),
        (39.0, 53.0, "He'd been in contact with Mamuro too, and when I traced the landmine back to its original source, it led me to the Major here."),
        (53.0, 66.0, "The three mines my group was supposed to use were the same model as the one Section 9 dug up at the graveyard. Assuming one of those three was buried and another killed the ranger, there's one more left unaccounted for."),
        (66.0, 73.0, "At the moment, all the clues we have point to you murdering Mamuro just so that you could steal every cent of his money."),
        (73.0, 79.0, "Right after I landed, I got a message in an attache case from him."),
    ]
    speakers = ["Speaker 1", "Speaker 2", "Speaker 2", "Speaker 1", "Speaker 1", "Speaker 2", "Speaker 2", "Speaker 2", "Speaker 2", "Speaker 2", "Speaker 1"]
    segments = [
        Segment(index, start + 3600, end + 3600, text, speaker=speakers[index - 1])
        for index, (start, end, text) in enumerate(texts, start=1)
    ]
    title = "Ghost in The Shell Sonic Craft Audio Dubbing Sample"
    basename = f"{title}_demo"
    json_path = data_dir / "library" / f"{basename}.json"
    excel_path = data_dir / "exports" / f"{basename}_transcript.xlsx"
    reference_path = data_dir / "exports" / f"{basename}_reference.xlsx"
    transcript = Transcript(
        id="demo", title=title, segments=segments, created_at="2026-12-14T16:21:00+02:00",
        duration=79.0, language="en", model="base", reference_path=str(reference_path),
        speaker_engine="SpeechBrain ECAPA-TDNN · local",
        json_path=str(json_path), excel_path=str(excel_path),
    )
    reference_segments = [Segment(segment.id, segment.start, segment.end, segment.text, speaker=segment.speaker) for segment in segments]
    reference_segments[2].text = "Secondly, the bullet you fired at the mobile landmine in the graveyard exactly matched the one that killed Lieutenant Colonel Mamuro."
    reference_segments[5].start += 0.240
    reference_segments[5].end += 0.240
    reference = Transcript(title="Reference subtitle workbook", segments=reference_segments, language="en")
    export_transcript_xlsx(reference, reference_path)
    export_transcript_xlsx(transcript, excel_path)
    transcript.save(json_path)
    comparison = compare_transcript(transcript, reference_segments, reference_path.name)
    comparison_json = data_dir / "comparisons" / f"{basename}_comparison.json"
    comparison.save(comparison_json)
    comparison_path = str(data_dir / "exports" / f"{basename}_comparison.xlsx")
    export_comparison_xlsx(comparison, comparison_path)
    return transcript, comparison, comparison_path
