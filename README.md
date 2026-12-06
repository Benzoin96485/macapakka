# macapakka

Generate a seven-part a cappella score and rehearsal audio from a recording. The arranger reads vocal attacks, keyboard lines, bass and harmony from the recording. The director assigns each phrase, writes chord changes and vocal figures, then revises the first score using its rendered parts and the original recording measurements. The rehearsal page plays the same bars in the original recording, first reading and final ensemble. [Design and commands](agent_system/docs/RECORDING_REDUCTION.md) · [主唱自检与对听](agent_system/docs/LEAD_REVIEW.md) · [两首重编、试听与逐项核对](agent_system/docs/PHRASE_SCORE_EVALUATION.md)

## Development entry points

- [《Everytime You Kissed Me》笛声与接句复核](agent_system/docs/STABILITY_REVIEW.md) traces the reported notes to their sources and compares the regenerated score with the artist’s arrangement.

- [《Everytime You Kissed Me》七声部重编](agent_system/docs/SCORE_FIRST_EVALUATION.md) includes the editable MuseScore score, an offline listening comparison, and the held-out transcription results.
- [先写谱、后演奏的编曲调研](agent_system/docs/SCORE_FIRST_RESEARCH.md) compares the frozen arrangement with an artist's score and tests a score-first MuseScore workflow.
- [`agent_system/`](agent_system/README.md): current source, installation, configuration, and usage.
- [`agent_system/vibacappella/`](agent_system/vibacappella/): audio analysis, arrangement, validation, and export.
- [`agent_system/tests/`](agent_system/tests/): offline tests.
- [`agent_system/examples/prime.toml`](agent_system/examples/prime.toml): Prime configuration.
- [`tools/`](tools/) and [`legacy/`](legacy/README.md): packaging tools and historical source. Some require historical data available only on the original machine.

## Installation and checks

Python 3.11 or later is required:

```sh
cd agent_system
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
```

Install audio analysis, rendering, and font dependencies as described in the system documentation. These dependencies are not distributed with the repository.

## Prime API key

Copy `agent_system/secrets/prime.env.example` to `prime.env` in the same directory and set `PRIME_API_KEY`. Edit an existing file directly. Optional `PRIME_MODEL` and `PRIME_TEAM_ID` values select the model and billing team. Environment variables override file values.

Actual credentials, environment files, recordings, run directories, experimental results, models, and local dependencies are excluded from version control. The example model is `z-ai/glm-5.4`; consult the Prime model catalog for availability and tool capabilities. Generated arrangements require human listening review.
