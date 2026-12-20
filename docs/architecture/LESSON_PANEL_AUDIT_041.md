# Frame-only panel diagnostic 0.4.1

2026-12-20 · ASSURED · Separate offline experiment. No activation or promotion.

Run the existing private review job with one extra opt-in switch.

```sh
python -B -m tools.bridge_video_positions /private/panel-output --lesson-review /private/job.json --panel-audit
python -B -m unittest discover -s tests -p 'test_*lesson*.py'
```

Use the verified sequence and profile packets from the review flow and the explicit reference-1500x888 layout. Requires NumPy and Pillow. All files and reports must remain private. Omit the switch to return to the original review path. The diagnostic never writes to an existing lesson or changes a grade.

For every full table image the observer checks orientation markers, counts alternating stack edges and compares them with digit strokes. The vertical stack is mapped to NS and the horizontal stack to EW for this calibrated interface only. A hidden stack cannot establish zero. A pair requires two readable values between one and six. A change in the interface or meaning of the axes requires separate calibration. Compass geometry is a rejection heuristic, not generic character recognition.

Four corners of the previous-trick panel are read independently of the center. Opposite corners are rotated for overlapping cards. A missing rank remains unknown. A stale miniature after undo does not establish a new trick. Even a complete panel does not establish order, controller, speaker, claim, acceptance or final score. Counter drops are possible branch boundaries and may also be new boards. No cross-frame interpolation through a missing counter.

The report fingerprints pixel observations before comparing to external labels. A panel or counter match alone never authorizes a change in coverage. Use the reviewed branch of the ordinary pipeline to compare legal turn order separately. Only same-frame evidence plus a one-step counter delta is marked step_consistent. This flag is not a verification of an entire attempt. Synthetic tests cover missing, corrupt and obscured counters, rotation, compass reversal, rollback, repeated state, gaps, ending screen, unaccepted claim request, default-off behavior and idempotent output. Before promotion, validate a separate full uninterrupted attempt with visible compass, both stacks, complete previous-trick transitions, and an independently verified ending. A result on the calibration layout is not a blind accuracy estimate.
