"""Shared output helpers: encode frames to MP4, write QC stills and contact sheets, all in memory.

    from render import encode, contact_sheet
    encode(frame_fn, duration_s, "video.mp4")            # frame_fn(t) -> cairo.ImageSurface (RGB24)
    contact_sheet([frame_fn(t) for t in times], "qc.jpg", cols=2)

frame_fn gets time in seconds. Rendering is parallel across CPU cores (GROWKAZ_JOBS, default: all cores), in order.
"""
import os, subprocess, multiprocessing as mp

FPS = 30


def to_pil(surf):
    """cairo RGB24 surface -> PIL RGB image, without a temp file."""
    from PIL import Image
    w, h = surf.get_width(), surf.get_height()
    return Image.frombuffer('RGBA', (w, h), bytes(surf.get_data()), 'raw', 'BGRA', surf.get_stride(), 1).convert('RGB')


def contact_sheet(surfs, out, cols=2, width=960):
    from PIL import Image
    ims = [to_pil(s) for s in surfs]
    w = width; h = round(ims[0].height * w / ims[0].width)
    rows = -(-len(ims) // cols)
    sheet = Image.new('RGB', (cols * w, rows * h))
    for i, im in enumerate(ims):
        sheet.paste(im.resize((w, h)), ((i % cols) * w, (i // cols) * h))
    sheet.save(out, quality=88)
    return out


_FN = None
def _work(i):
    s = _FN(i / FPS)
    return bytes(s.get_data())


def encode(frame_fn, duration, out, fps=FPS, crf=18, jobs=None):
    """Render frame_fn(t) for t in [0, duration) and pipe to ffmpeg (H.264, yuv420p, +faststart)."""
    global _FN, FPS
    FPS = fps; _FN = frame_fn
    s0 = frame_fn(0.0); w, h = s0.get_width(), s0.get_height()
    n = int(round(duration * fps))
    p = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', f'{w}x{h}', '-r', str(fps), '-i', '-',
                          '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out],
                         stdin=subprocess.PIPE)
    jobs = jobs or int(os.environ.get('GROWKAZ_JOBS', 0)) or os.cpu_count() or 1
    if jobs > 1 and 'fork' in mp.get_all_start_methods():
        with mp.get_context('fork').Pool(jobs) as pool:
            for buf in pool.imap(_work, range(n), chunksize=4):
                p.stdin.write(buf)
    else:
        for i in range(n):
            p.stdin.write(_work(i))
    p.stdin.close(); p.wait()
    if p.returncode: raise SystemExit(f'ffmpeg failed ({p.returncode}) writing {out}')
    return out
