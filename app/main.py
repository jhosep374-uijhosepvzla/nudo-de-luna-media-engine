import os
import subprocess
import tempfile
import uuid
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

app = FastAPI(title="Nudo de Luna Media Engine")

OUTPUT_DIR = "/tmp/nudo_de_luna_output"
os.makedirs(OUTPUT_DIR, exist_ok=True)


@app.get("/")
def root():
    return {"service": "Nudo de Luna Media Engine", "status": "running"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/generate-video")
async def generate_video(
    image: UploadFile = File(...),
    audio: UploadFile = File(...),
    script_text: Optional[str] = Form(None),
    add_outro: Optional[bool] = Form(False),
):
    job_id = str(uuid.uuid4())[:8]
    work_dir = tempfile.mkdtemp(prefix=f"nudo_{job_id}_")

    image_path = os.path.join(work_dir, "input_image" + os.path.splitext(image.filename or "img.jpg")[1])
    audio_path = os.path.join(work_dir, "input_audio" + os.path.splitext(audio.filename or "audio.mp3")[1])
    output_path = os.path.join(OUTPUT_DIR, f"nudo_de_luna_{job_id}.mp4")

    with open(image_path, "wb") as f:
        f.write(await image.read())
    with open(audio_path, "wb") as f:
        f.write(await audio.read())

    # Video base: imagen con zoom/pan suave (Ken Burns), 1080x1920 (formato Reel/Story),
    # duración ajustada al audio (-shortest), sin concat de clips adicionales
    # -> evita el bug de SAR mismatch que rompía Nexa Media Engine.
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", image_path,
        "-i", audio_path,
        "-t", "12",
        "-filter_complex",
        (
            # zoompan trabaja en resolución baja (540x960) para no explotar RAM
            # (cada frame del zoompan se guarda en memoria como buffer sin comprimir);
            # el scale final a 1080x1920 sucede una sola vez, ya comprimido a video.
            "[0:v]scale=540:960:force_original_aspect_ratio=increase,"
            "crop=540:960,setsar=1,"
            "zoompan=z='min(zoom+0.0012,1.15)':d=150:s=540x960:fps=15,"
            "scale=1080:1920[v]"
        ),
        "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-threads", "1",
        "-c:a", "aac", "-b:a", "96k",
        "-af", "afade=t=out:st=10.5:d=1.5",
        "-shortest",
        "-max_muxing_queue_size", "1024",
        output_path,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=170)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=500, detail="Timeout generando el video (ffmpeg tardó más de 180s).")

    if result.returncode != 0 or not os.path.exists(output_path):
        raise HTTPException(
            status_code=500,
            detail=f"Error generando video: {result.stderr[-1500:]}",
        )

    return FileResponse(
        output_path,
        media_type="video/mp4",
        filename=f"nudo_de_luna_{job_id}.mp4",
    )
