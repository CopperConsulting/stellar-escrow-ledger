#!/usr/bin/env python3
"""Regenerate demo.mp4 + docs/demo.mp4: PIL slides (render_surface.SLIDES)
timed to per-slide narration clips in demo/narration/NN.mp3 (+0.6s pad).
Narration text: docs/video-narration.txt (one line per slide, same order).
Missing clip -> 7.5s silence + WARNING (never silently claim narration).
Automation doc: purpose=demo video regen; invocation=
`python3 scripts/make_demo_video.py`; inputs=slides+narration mp3s;
outputs=demo.mp4, docs/demo.mp4 (identical); fail mode=exception;
evidence=ffprobe/sha256 in docs/VIDEO-AUDIT.md; disable=do not run;
negative control=missing clip prints WARNING, segment volumedetect=silence."""
import subprocess, sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_surface
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
subprocess.run([sys.executable, "scripts/render_surface.py"], check=True)
os.makedirs("/tmp/segments", exist_ok=True)
segs = []
for i in range(len(render_surface.SLIDES)):
    clip = f"demo/narration/{i:02d}.mp3"
    seg = f"/tmp/segments/{i:02d}.mp4"
    if os.path.exists(clip):
        dur = float(json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "json", clip]))["format"]["duration"]) + 0.6
        audio = ["-i", clip, "-af", "apad=pad_dur=0.6,aresample=44100"]
    else:
        print(f"WARNING: narration clip missing: {clip} (silent 7.5s slide)")
        dur = 7.5
        audio = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1",
                    "-i", f"/tmp/slides/{i:02d}.png", *audio,
                    "-vf", "fps=30,format=yuv420p", "-c:v", "libx264",
                    "-preset", "medium", "-crf", "20", "-c:a", "aac",
                    "-t", f"{dur:.3f}", seg], check=True)
    segs.append(seg)
    print(f"slide {i}: {dur:.2f}s narration={'yes' if os.path.exists(clip) else 'MISSING'}")
with open("/tmp/segments/concat.txt", "w") as f:
    for s in segs:
        f.write(f"file '{s}'\n")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                "-i", "/tmp/segments/concat.txt", "-c", "copy",
                "-movflags", "+faststart", "demo.mp4"], check=True)
subprocess.run(["cp", "demo.mp4", "docs/demo.mp4"], check=True)
print("demo.mp4 + docs/demo.mp4 written")
