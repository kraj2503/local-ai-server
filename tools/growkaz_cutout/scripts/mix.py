"""Final mix and mux: voice + sound effects + optional music bed (ducked under the voice), mastered to -14 LUFS.

    python3 mix.py video.mp4 out.mp4 [--voice voice.wav] [--sfx sfx.wav] [--music bed.mp3] [--music-db -16] [--sfx-gain 0.45]

Any input can be left out (e.g. a silent-cut western with only --sfx). The music loops to the video length and is
side-chain ducked by the voice. Uses only ffmpeg.
"""
import argparse, subprocess

ap = argparse.ArgumentParser()
ap.add_argument('video'); ap.add_argument('out')
ap.add_argument('--voice'); ap.add_argument('--sfx'); ap.add_argument('--music')
ap.add_argument('--music-db', type=float, default=-16.0); ap.add_argument('--sfx-gain', type=float, default=0.45)
ap.add_argument('--lufs', type=float, default=-14.0)
a = ap.parse_args()

dur = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', a.video]))
cmd = ['ffmpeg', '-y', '-v', 'error', '-i', a.video]
chains, labels, i = [], [], 1
fmt = 'aresample=48000,aformat=channel_layouts=stereo'
if a.voice:
    cmd += ['-i', a.voice]; chains.append(f'[{i}:a]{fmt},apad=whole_dur={dur}[v0]'); i += 1
if a.sfx:
    cmd += ['-i', a.sfx]; chains.append(f'[{i}:a]{fmt},volume={a.sfx_gain},apad=whole_dur={dur}[s]'); labels.append('[s]'); i += 1
if a.music:
    cmd += ['-stream_loop', '-1', '-i', a.music]
    chains.append(f'[{i}:a]{fmt},atrim=0:{dur},afade=t=out:st={max(0, dur - 1.5)}:d=1.5,volume={a.music_db}dB[m0]')
    if a.voice:
        chains.append('[v0]asplit[v][vk]')
        chains.append('[m0][vk]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[m]')
    else:
        chains.append('[m0]anull[m]')
    labels.append('[m]'); i += 1
if a.voice:
    if not a.music: chains.append('[v0]anull[v]')
    labels.insert(0, '[v]')
if not labels: raise SystemExit('nothing to mix: give --voice, --sfx and/or --music')
chains.append(f'{"".join(labels)}amix=inputs={len(labels)}:normalize=0,atrim=0:{dur},loudnorm=I={a.lufs}:TP=-1.5:LRA=11[a]')
cmd += ['-filter_complex', ';'.join(chains), '-map', '0:v:0', '-map', '[a]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
        '-movflags', '+faststart', a.out]
subprocess.run(cmd, check=True)
print(a.out)
