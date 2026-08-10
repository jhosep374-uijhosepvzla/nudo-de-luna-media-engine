import os
import subprocess
import tempfile
import threading
import uuid
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

app = FastAPI(title="Nudo de Luna Media Engine")

OUTPUT_DIR = "/tmp/nudo_de_luna_output"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Estado de los trabajos en memoria: {job_id: {"status": "processing"|"done"|"error", "error": str|None}}
JOBS = {}


@app.get("/")
def root():
    return {"service": "Nudo de Luna Media Engine", "status": "running"}


@app.get("/health")
def health():
    return {"status": "ok"}


def _run_ffmpeg(job_id: str, image_path: str, audio_path: str, output_path: str):
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", image_path,
        "-i", audio_path,
        "-t", "12",
        "-filter_complex",
        (
            "[0:v]scale=480:854:force_original_aspect_ratio=increase,"
            "crop=480:854,setsar=1,"
            "zoompan=z='min(zoom+0.0012,1.15)':d=150:s=480x854:fps=12,"
            "scale=1080:1920[v]"
        ),
        "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-threads", "1",
        "-c:a", "aac", "-b:a", "96k",
        "-af", "afade=t=out:st=10.5:d=1.5",
        "-shortest",
        "-max_muxing_queue_size", "1024",
        output_path,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=170)
        if result.returncode != 0 or not os.path.exists(output_path):
            JOBS[job_id] = {"status": "error", "error": result.stderr[-1500:]}
            return
        JOBS[job_id] = {"status": "done", "error": None}
    except subprocess.TimeoutExpired:
        JOBS[job_id] = {"status": "error", "error": "Timeout generando el video (ffmpeg tardó más de 170s)."}
    except Exception as e:
        JOBS[job_id] = {"status": "error", "error": str(e)}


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

    JOBS[job_id] = {"status": "processing", "error": None}

    # Procesa en un hilo aparte: esta respuesta HTTP vuelve YA, sin esperar
    # a que ffmpeg termine. Así ninguna conexion queda abierta mas de 1-2s,
    # evitando el timeout de proxy de Cloudflare/Render (~30-60s en plan Free).
    thread = threading.Thread(
        target=_run_ffmpeg,
        args=(job_id, image_path, audio_path, output_path),
        daemon=True,
    )
    thread.start()

    return {"job_id": job_id, "status": "processing"}


@app.get("/video-status/{job_id}")
def video_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job_id no encontrado")
    return {"job_id": job_id, "status": job["status"], "error": job.get("error")}


@app.get("/video-download/{job_id}")
def video_download(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job_id no encontrado")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"El video aun no esta listo (status: {job['status']})")

    output_path = os.path.join(OUTPUT_DIR, f"nudo_de_luna_{job_id}.mp4")
    if not os.path.exists(output_path):
        raise HTTPException(status_code=404, detail="Archivo de video no encontrado en disco")

    return FileResponse(
        output_path,
        media_type="video/mp4",
        filename=f"nudo_de_luna_{job_id}.mp4",
    )
