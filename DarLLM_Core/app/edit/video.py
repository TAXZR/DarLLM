"""Changes videos and recordings with FFmpeg, which is downloaded the first time that it is needed."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.errors import DiskFull, ModelBusy
from app.core.model_system.downloads import Job
from app.core.turn import Turn
from app.edit.boxed import explained
from app.edit.steps import SOUNDS, EditProblem
from app.media import engines
from app.media.catalog import Engine
from app.media.engine_downloads import EngineDownloads
from app.reader.box import GB, Box
from app.reader.client import move

logger = logging.getLogger(__name__)

# What a file may turn out to be, whatever its name says. Playlists are missing on
# purpose: they make FFmpeg open other files and addresses.
_READERS = "mov,mp4,m4a,3gp,matroska,webm,avi,asf,mp3,wav,w64,ogg,flac,aac,amr,amrnb,amrwb,gif,mpeg,mpegts"
_SOURCE = "the file"  # Where it lies is known only inside the box.
_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", _READERS, "-i", _SOURCE]
_DURATION = re.compile(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")
_VIDEO = re.compile(r"Stream #0:\d+.*?: Video: (\w+)(.*)")
_SOUND = re.compile(r"Stream #0:\d+.*?: Audio: (\w+)")
_HDR = ("smpte2084", "arib-std-b67")
_LONGEST_GIF = 60
_SOUND_CODECS = {
    "mp3": ["-c:a", "libmp3lame"], "m4a": ["-c:a", "aac"], "wav": ["-c:a", "pcm_s16le"],
    "ogg": ["-c:a", "libopus"], "flac": ["-c:a", "flac"],
}
_RATES = {"mp3": 192, "m4a": 160, "ogg": 112}  # Thousands of bits each second.
_LEVELS = {"light": (27, 1080, 96), "strong": (31, 720, 64)}


class Tool(EngineDownloads):
    """FFmpeg on this computer. It is a program of its own, so its licence does not reach into DarLLM."""

    def __init__(self, engines_dir: Path, engine: Engine) -> None:
        super().__init__(engines_dir, lambda: None)
        self.engines_dir = self.models_dir
        self.engine = engine

    def folder(self, turn: Turn) -> Path:
        """Return the folder of FFmpeg, and bring it first when it is missing."""
        place = engines.place(self.models_dir, self.engine)
        if engines.is_ready(self.models_dir, self.engine):
            return place
        if not self.active:
            try:
                self._bring()
            except ModelBusy:
                pass  # Another conversation was faster.
            except DiskFull as exc:
                raise EditProblem("أداة الفيديو تنزل مرة وحدة بس، وما فيه مساحة كافية لها في القرص. فضي شوي وجرب.") from exc
        job = self.job
        while self.active:
            if turn.stopped:
                self.pause()
                turn.check()
            turn.report("edit_tool", job.done, job.total)
            self._thread.join(0.3)
        if job.state != "done":
            turn.check()
            logger.error("FFmpeg did not arrive: %s", job.error)
            raise EditProblem(
                "ما فيه مساحة كافية في القرص لأداة الفيديو. فضي شوي وجرب." if job.error == "disk_full" else
                "أداة الفيديو تنزل من النت أول مرة بس، وما قدرت أنزلها الحين. تأكد من النت وجرب مرة ثانية، والتنزيل يكمل من مكانه."
            )
        return place

    def _bring(self) -> None:
        begun = self._begun(self.engine)
        job = Job(self.engine.name, "download", self.engine.size, begun)
        # Unpacked it takes about three times more.
        self._begin(job, self.engine.size * 4, lambda: self._bring_engine(self.engine))


@dataclass(frozen=True, slots=True)
class About:
    seconds: float
    video: str  # The codec, or "" when there is only sound.
    sound: str
    plain: bool  # Every player shows this kind of picture.
    hdr: str  # How bright colors are written, when it is not the ordinary way.


class Editor:
    def __init__(self, folder: Path, engine: Engine, turn: Turn) -> None:
        self.folder, self.program, self.turn = folder, folder / engine.program, turn
        if os.name != "nt" and self.program.is_file():
            self.program.chmod(0o755)

    def _run(self, box: Box, arguments: list[str | Path], seconds: float = 0, share: tuple[float, float] = (0, 1)) -> tuple[int, str]:
        def progress(line: str) -> None:
            if seconds and line.startswith("out_time_us=") and line[12:].isdecimal():
                part = min(1.0, int(line[12:]) / 1e6 / seconds)
                self.turn.report("edit_video", int(100 * (share[0] + part * share[1])), 100)

        return box.run(
            [self.program, "-hide_banner", "-nostdin", *(box.files[0] if part is _SOURCE else part for part in arguments)],
            self.turn, memory=8 * GB, quiet=300, on_line=progress, libraries=self.folder,
        )

    def _box(self, path: Path) -> Box:
        return Box([path], programs=[self.folder])

    def look(self, path: Path) -> About:
        with explained(path), self._box(path) as box:
            _, said = self._run(box, _INPUT)
        # Songs carry their cover as a video of one picture.
        streams = [line for line in said.splitlines() if "attached pic" not in line]
        video = next(filter(None, map(_VIDEO.search, streams)), None)
        sound = next(filter(None, map(_SOUND.search, streams)), None)
        if not video and not sound:
            logger.warning("FFmpeg could not open a file:\n%s", said)
            raise EditProblem(f"«{path.name}» خربان أو نوعه ما أعرفه، فما قدرت أفتحه.")
        found = _DURATION.search(said)
        seconds = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3]) if found else 0.0
        details = video[2] if video else ""
        return About(
            seconds, video[1] if video else "", sound[1] if sound else "",
            bool(re.search(r"\byuvj?420p\b", details)), next((name for name in _HDR if name in details), ""),
        )

    def change(self, path: Path, target: Path, about: About, step: dict[str, Any]) -> float:
        """Cut, turn, resize and convert as ``step`` says, and return the length of the result in seconds."""
        name = target.suffix[1:]
        if name in SOUNDS and not about.sound:
            raise EditProblem(f"«{path.name}» ما فيه صوت أطلعه.")
        if name not in SOUNDS and not about.video:
            raise EditProblem(f"«{path.name}» صوت بس، فما ينفع أحوله إلى فيديو.")
        if name in SOUNDS and step.get("mute"):
            raise EditProblem(f"«{path.name}» صوت بس، ولو شلت الصوت ما بقى شي.")
        begin, end = _span(about.seconds, step)
        length = max(0.0, end - begin)
        cut = "start" in step or "end" in step
        # Before the input it jumps there at once, and is still exact when the picture is made anew.
        place = [*(["-ss", f"{begin:.3f}"] if begin else []), *_INPUT]
        # After the input, because a length there counts what comes out.
        if cut:
            # Without a known length or end, it goes on to where the file ends.
            place += [*(["-t", f"{length:.3f}"] if length else []), "-map_chapters", "-1"]
        if name == "gif":
            if length > _LONGEST_GIF or not length and about.video != "gif":
                raise EditProblem("الـ GIF ينفع لمقطع قصير، أقل من دقيقة. حدد لي من وين لوين أقص.")
            shape = [*_turned(step), *_tone(about), _scaled(step.get("height", 480))]
            picture = f"[0:v:0]{','.join([*shape, 'fps=12'])},split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer"
            arguments = [*place, "-filter_complex", picture, "-an", "-loop", "0"]
        elif name in SOUNDS:
            same = {"m4a": "aac", "mp3": "mp3"}.get(name) == about.sound and not cut
            rate = ["-b:a", f"{_RATES[name]}k"] if name in _RATES else []
            arguments = [*place, "-map", "0:a:0", "-vn", *(["-c:a", "copy"] if same else [*_SOUND_CODECS[name], *rate])]
        else:
            quiet = step.get("mute") or not about.sound
            shaped = step.get("turn") or step.get("height")
            # What every player opens already is copied as it is: at once, and nothing is lost.
            if name == "mp4" and about.video == "h264" and about.plain and not cut and not shaped:
                picture = ["-c:v", "copy"]
            else:
                shape = ",".join([*_turned(step), *_tone(about), _scaled(step.get("height"))])
                picture = ["-vf", shape, *_picture_codec(name)]
            arguments = [*place, "-map", "0:v:0", *picture, *self._sound(name, about, bool(quiet), cut)]
        self._make(path, [arguments], target, length)
        return length

    @staticmethod
    def _sound(name: str, about: About, quiet: bool, cut: bool, rate: int = 160) -> list[str]:
        if quiet:
            return ["-an"]
        if name == "webm":
            return ["-map", "0:a:0", "-c:a", "libopus", "-ac", "2", "-b:a", "128k"]
        if about.sound in {"aac", "mp3"} and not cut and rate >= 160:
            return ["-map", "0:a:0", "-c:a", "copy"]
        return ["-map", "0:a:0", "-c:a", "aac", "-ac", "2", "-b:a", f"{rate}k"]

    def compress(self, path: Path, target: Path, about: About, level: str, most: int | None) -> None:
        crf, height, rate = _LEVELS[level]
        place = _INPUT
        if not about.video:
            if most:
                rate = min(160, int(most * 8 / 1000 / max(about.seconds, 1) * 0.96))
                if rate < 24 or not about.seconds:
                    raise EditProblem("ما أقدر أوصله لهالحجم ويبقى مسموع. جرب حجم أكبر، أو قص منه.")
            sound = ["-map", "0:a:0", "-vn", "-c:a", "aac", "-b:a", f"{rate}k"]
            # A voice needs one side only. At such rates two sides would sound worse.
            self._make(path, [[*place, *sound, *(["-ac", "1"] if rate <= 64 else ["-ac", "2"])]], target, about.seconds)
            return
        turned = _tone(about)
        if not most:
            shape = ",".join([*turned, _scaled(height)])
            self._make(path, [[*place, "-map", "0:v:0", "-vf", shape, *_picture_codec("mp4", crf),
                               *self._sound("mp4", about, not about.sound, False, rate)]], target, about.seconds)
            return
        if not about.seconds:
            raise EditProblem("ما قدرت أعرف طول الفيديو، فما أقدر أحسب له حجم معين. جرب الضغط العادي.")
        total = most * 8 / 1000 / about.seconds * 0.96  # The file has notes of its own besides picture and sound.
        rate = (128 if total > 1200 else 64 if total > 250 else 32) if about.sound else 0
        left = int(total - rate)
        if left < 60:
            raise EditProblem("ما أقدر أوصله لهالحجم ويبقى واضح. جرب حجم أكبر، أو قص منه.")
        height = 1080 if left > 2500 else 720 if left > 1000 else 480 if left > 350 else 360
        picture = ["-map", "0:v:0", "-vf", ",".join([*turned, _scaled(height)]), "-c:v", "libx264", "-preset", "medium",
                   "-b:v", f"{left}k", "-pix_fmt", "yuv420p"]
        # The first pass learns where the difficult parts are, so the second one meets the size.
        self._make(path, [
            [*place, *picture, "-pass", "1", "-passlogfile", "pass", "-an", "-f", "null"],
            [*place, *picture, "-pass", "2", "-passlogfile", "pass", *self._sound("mp4", about, not about.sound, False, rate)],
        ], target, about.seconds)

    def _make(self, path: Path, runs: list[list[str]], target: Path, seconds: float) -> None:
        """Do the runs one after the other. Only the last one makes the file."""
        made, part = f"made{target.suffix}", 1 / len(runs)
        ending = ["-movflags", "+faststart"] if target.suffix in {".mp4", ".m4a"} else []
        with explained(path), self._box(path) as box:
            for number, arguments in enumerate(runs):
                last = number == len(runs) - 1
                self.turn.report("edit_video", int(100 * number * part), 100)
                code, said = self._run(
                    box, ["-y", *arguments, "-sn", "-dn", *(ending if last else []), "-progress", "pipe:1", "-nostats", made if last else "-"],
                    seconds, (number * part, part),
                )
                if code or last and not ((box.folder / made).is_file() and (box.folder / made).stat().st_size):
                    logger.error("FFmpeg ended with %s:\n%s", code, said)
                    if "No space left" in said:
                        raise EditProblem("امتلى القرص قبل ما أخلص. فضي مساحة وجرب مرة ثانية.")
                    raise EditProblem("ما ضبط معي هالملف. ممكن فيه جزء خربان. التفاصيل في ملف السجل: logs\\darllm.log")
            move(box, made, target)


def _span(seconds: float, step: dict[str, Any]) -> tuple[float, float]:
    """Return where the cut begins and ends. A time below zero counts from the end.

    Both are the same when nobody knows where the file ends.
    """
    begin, end = step.get("start", 0.0), step.get("end", seconds)
    if not seconds:
        if begin < 0 or end < 0:
            raise EditProblem("ما قدرت أعرف طول الملف. حدد لي الوقت من بدايته.")
        if "end" not in step:
            return begin, begin
        if end <= begin:
            raise EditProblem("نهاية المقطع لازم تكون بعد بدايته.")
        return begin, end
    begin, end = (max(0.0, seconds + value) if value < 0 else value for value in (begin, end))
    end = min(end, seconds)
    if begin >= seconds:
        raise EditProblem(f"طول الملف {clock(seconds)} بس، فما فيه شي بعد {clock(begin)}.")
    if end <= begin:
        raise EditProblem("نهاية المقطع لازم تكون بعد بدايته.")
    return begin, end


def _picture_codec(name: str, crf: int = 21) -> list[str]:
    if name == "webm":
        return ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-cpu-used", "4", "-deadline", "good", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast" if crf < 25 else "medium", "-crf", str(crf), "-pix_fmt", "yuv420p"]


def _turned(step: dict[str, Any]) -> list[str]:
    return {90: ["transpose=clock"], 270: ["transpose=cclock"], 180: ["hflip", "vflip"]}.get(step.get("turn"), [])


def _scaled(height: int | None) -> str:
    """Name a size by the shorter side, as "720p" does, never enlarge, and keep both sides even."""
    if not height:
        return "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    height -= height % 2
    return f"scale='if(gt(iw,ih),-2,trunc(min({height},iw)/2)*2)':'if(gt(iw,ih),trunc(min({height},ih)/2)*2,-2)'"


def _tone(about: About) -> list[str]:
    """Bring the bright colors of a new phone into the ordinary range. Without this they look washed out."""
    if not about.hdr:
        return []
    # White paper is 203 nits in such a video, and its brightest light 1000.
    return ["zscale=t=linear:npl=203", "format=gbrpf32le", "zscale=p=bt709", "tonemap=mobius:param=0.3:peak=4.9:desat=0",
            "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p"]


def clock(seconds: float) -> str:
    whole = round(seconds)
    hours, rest = divmod(whole, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


