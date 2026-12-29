#!/usr/bin/env python3
"""Regenerate demo.mp4 (current features, 337 tests, 60s) from PIL slides via ffmpeg. Silent AAC track for player compatibility."""
import subprocess, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_surface
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
subprocess.run([sys.executable, "scripts/render_surface.py"], check=True)
with open("/tmp/slides/concat.txt", "w") as f:
    for i in range(len(render_surface.SLIDES)):
        f.write(f"file '/tmp/slides/{i:02d}.png'\nduration 7.5\n")
subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i","/tmp/slides/concat.txt",
  "-f","lavfi","-i","anullsrc=channel_layout=stereo:sample_rate=44100",
  "-vf","fps=30,format=yuv420p","-c:v","libx264","-preset","medium","-crf","20",
  "-c:a","aac","-t","60","-movflags","+faststart","demo.mp4"], check=True)
subprocess.run(["cp","demo.mp4","docs/demo.mp4"], check=True)
print("demo.mp4 + docs/demo.mp4 written")
