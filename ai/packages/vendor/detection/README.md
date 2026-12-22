# SHAWAF Detection Pipeline

This repository contains the recorded-video person detection branch of SHAWAF. It is intentionally
runnable without the future NestJS, FastAPI, Celery, Redis, PostgreSQL, Qdrant, or object-storage
services. Local artifacts implement the persistence boundary until the backend replaces that sink.

**Backend integration:** the worker calls the adapters in `src/shawaf_detection/integration/`
(`TrackingAdapter`, `AttributesAdapter`, `ChunkDecoder`, `select_evidence`), following the SHAWAF
Shared Architecture v1.0. See `BACKEND_INTEGRATION.md`. Boxes in all outputs are
`[x1, y1, x2, y2]` arrays normalized to the original frame.

## Current behavior

The pipeline:

1. Validates configuration and creates immutable run identifiers.
2. Probes and decodes the original video using media presentation timestamps.
3. Loads `best.pt` once through an Ultralytics adapter.
4. Runs batched person detection and normalizes boxes to the original frame.
5. Validates every detection and writes it incrementally as JSONL.
6. Sends the same detections to ShawafHybrid + ReID (`ShawafTracking/shawaf_hybrid_reid`), the default
   tracker (appearance features where motion is ambiguous, plus offline tracklet stitching), built on
   ShawafHybrid (`ShawafTracking/shawaf_hybrid`):
   a vectorised CAT core plus the parts selected on the MOT17 first half (height-modulated IoU and
   gating before assignment), with FastCMC camera-motion compensation. It beats tuned CAT on the
   MOT17 held-out half (66.86 vs 66.70 HOTA, 9 fewer ID switches) at about twice CAT's speed. The
   older benchmark wrappers (CAT, ByteTrack, BoT-SORT, TrackTrack) can still be selected with
   `tracking.name`.
7. Maintains stable system tracklet IDs and distinguishes detected from tracker-predicted boxes.
8. Selects actual-detection crops using temporal diversity and person-box size from each tracklet.
9. Aggregates the ConvNeXt UPAR attribute checkpoint over those crops.
10. Publishes only visible clothing/accessory attributes. Age and gender heads are intentionally
    excluded to match the shared architecture.
11. Emits versioned envelopes and writes an atomic run manifest and machine-readable metrics.

## Architecture boundary

```text
Video → PyAV decoder → person detector → normalized detections
                                      ↓
          ShawafHybrid tracker + FastCMC adapter
                                      ↓
                    quality-aware crop selector
                                      ↓
                    ConvNeXt attribute adapter
                                      ↓
                         local artifact sink
```

Every model remains behind an adapter. A future backend integration replaces `LocalArtifactSink`
with database and object-storage implementations without changing detection, tracking, or attribute
contracts.

## Setup

Use Python 3.11. The checkpoint was saved with Ultralytics 8.4.185, which is pinned in this project.

```bash
uv venv --python 3.11
source .venv/bin/activate
uv pip install -e '.[dev]'
```

The default tracker, ShawafHybrid, is plain NumPy/SciPy/OpenCV code inside ShawafTracking. Keep
the ShawafTracking repository next to this one (`tracking.tracking_repository: ../ShawafTracking`)
and pull it to get tracker updates. Its parameters come from
`ShawafTracking/shawaf_hybrid/configs/best_params.json` for the configured `dataset_profile`
(MOT17 by default). Individual values can be overridden in `tracking.parameters`, for example:

```yaml
tracking:
  name: Hybrid
  parameters: {out_gate: 0.3}
```

With `tracking.reid.enabled: true` (the default) the adapter uses ShawafHybrid + ReID from
`ShawafTracking/shawaf_hybrid_reid` instead: the ReID team's OSNet-AIN x1.0 features are computed
only for boxes whose motion match is ambiguous, lost tracks are relinked by appearance, and after
the run broken tracklets of the same person are stitched (`reid.stitch`). Parameters come from
`shawaf_hybrid_reid/configs/best_params_reid.json` (`reid_offline` with stitching, `reid_online`
without). On the MOT17 held-out half this cuts ID switches 171 → 151 (HOTA 66.86 → 66.97). The
checkpoint (85 MB) goes to `reid/` and is fetched by `setup.sh`, or by hand:

```bash
python -c "import sys; sys.path.insert(0, '../ShawafTracking/shawaf_hybrid_reid'); \
import reid_embedder; reid_embedder.download(dst_dir='reid')"
```

ReID costs tracking time (more on crowded scenes); set `tracking.reid.enabled: false` for the
motion-only tracker.

Selecting one of the older benchmark wrappers (`name: CAT`, `ByteTrack`, `BoT-SORT`,
`TrackTrack`) needs their upstream clones under `.runtime/tracker_repos`, as described in the
ShawafTracking README.

## Measuring tracking quality

Accuracy needs ground truth: a clip where a person confirmed who is who. The tracker's boxes are
mostly right, so labelling is reduced to checking identities in the browser:

```bash
# 1. Cut a clip (2 minutes from 0:20), run the pipeline on it, prepare photo strips
shawaf-detect prepare-annotation --video plumber.mkv --start 20 --duration 120 --config configs/gpu.yaml
#    -> annotation/plumber_20s_120s/
#    Short video? Annotate the original instead (no re-encoded copy), optionally reusing a run:
#    shawaf-detect prepare-annotation --video plumber.mkv --full [--run-dir artifacts/<run>]

# 2. Fix identities in the browser (opens automatically; decisions save as you go)
shawaf-detect review annotation/plumber_20s_120s
#    select cards of one person -> "Same person"; ID jumps to someone else -> click the
#    scissors between two photos; false track -> "Not a person"; then "Export ground truth"

# 3. Score runs on the same clip (e.g. ReID vs motion only)
shawaf-detect evaluate --gt annotation/plumber_20s_120s/ground_truth.zip \
    --video annotation/plumber_20s_120s/clip.mp4 --names reid,motion <reid_run> <motion_run>
```

`evaluate` reports HOTA, AssA, DetA, IDF1, ID switches, MOTA, FP and FN (TrackEval, IoU 0.5;
install with `uv pip install -e '.[eval]'`). For ReID, watch IDF1, AssA and IDSW.

Ground truth keeps the detected boxes of each confirmed person and fills gaps of up to 30 frames;
predicted (coasting) boxes are not used. People the detector never found are not in it. To add
them, import `cvat_draft.zip` into CVAT (task label `person`, Upload annotations → MOT 1.1), draw
them, and export MOT 1.1 instead. Faded cards in the review page are on screen at the same time
as the selected one, so they cannot be the same person; "sort by look" orders the rest by
clothing colour (independent of the ReID model).

Check all runtime prerequisites before a long video run:

```bash
shawaf-detect doctor --config configs/default.yaml
```

The default configuration uses CPU so the integration path can be validated without a working
NVIDIA driver. Change `device` in `configs/default.yaml` after CUDA is available. CPU execution of
both models will be substantially slower.

## Performance settings

| Setting | Default | Effect |
|---|---|---|
| `parallel_stages` | `true` | Decoding (thread), detection (main thread) and tracking + writing (thread) overlap. Output is byte-identical to sequential mode. Gains come on GPU, where detection no longer uses every CPU core. |
| `detector.batch_size` | `16` | Frames per detector call. |
| `detector.half` | `true` | FP16 detector inference on CUDA (ignored on CPU). |
| `detector.sample_every_n_frames` | `1` | `2` detects and tracks every 2nd frame: about 1.5× faster end to end, fewer short tracklets, slightly weaker tracking in fast motion. |

Video decoding uses PyAV's frame threading. `metrics.json` reports `stage_seconds` (busy time per
stage; with `parallel_stages` they overlap, so their sum can exceed `wall_time_seconds`).

## Run

```bash
shawaf-detect run --video testVideo.mkv --config configs/default.yaml
```

The command prints the processing run ID and artifact directory. Validate an existing bundle with:

```bash
shawaf-detect validate artifacts/<processing-run-id>
```

Create a presentation image and annotated tracking video from a completed run:

```bash
shawaf-detect visualize artifacts/<processing-run-id> --video testVideo.mkv
```

Export backend-facing JSON Schemas with:

```bash
shawaf-detect export-schemas --output schemas
```

## Artifact bundle

```text
artifacts/<processing-run-id>/
├── run.json
├── video.json
├── metrics.json
├── detections/frame-detections.jsonl
└── envelopes/
    ├── detection.json
    ├── tracking.json
    ├── evidence.json
    └── attributes.json
```

`run.json` is written first with `running`, then atomically replaced with the terminal status. A
failed stage never publishes partial records. Detection JSONL is also committed atomically.

## Tests

```bash
pytest
```

The pipeline test uses fake decoder and detector adapters, so it does not load the checkpoint or
require a GPU. Model integration is tested separately by running the CLI on the shared fixture.


## Model weights and test videos (not in git)

Weights are kept out of the repository (`attributes_best.pt` is over GitHub's 100 MB file limit).
Put them in this folder:

| File | Size | Source |
|---|---|---|
| `best.pt` | 20 MB | person detector: from the team handover zip (`shawaf-ml-handover.zip`) |
| `attributes_best.pt` | 107 MB | attribute model: from the handover zip |
| `reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth` | 82 MB | ReID: downloaded by `setup.sh` (sha256-checked) |

The tracker code is in the ShawafObjectTracking repository; clone it next to this folder as
`../ShawafTracking`. Test videos and annotations show real people and are shared only inside the
team.
