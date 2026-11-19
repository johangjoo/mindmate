"""Three actual notebook frames per round; no camera or disk access."""
import math


class PhotoRound:
    OFFSETS = (0.0, 5.0, 10.0)
    TOLERANCE = .25

    def __init__(self, since, serial):
        self.since = since
        self.serial = serial
        self.frames = []
        self.elapsed = 0.0

    def update(self, candidates, now):
        frames = sorted((dict(f) for f in candidates
                         if math.isfinite(f['captured_at']) and self.since < f['captured_at'] <= now),
                        key=lambda f: f['captured_at'])
        if not frames:
            return True
        if now-frames[-1]['captured_at'] > 2:
            return False
        if not self.frames:
            self.frames.append(frames[0])
        first = self.frames[0]['captured_at']
        self.elapsed = round(min(10, max(0, frames[-1]['captured_at']-first)), 1)
        while len(self.frames) < 3:
            target = first+self.OFFSETS[len(self.frames)]
            choices = [f for f in frames if f['captured_at'] > self.frames[-1]['captured_at']]
            match = min(choices, key=lambda f: abs(f['captured_at']-target)) if choices else None
            if match and abs(match['captured_at']-target) <= self.TOLERANCE:
                self.frames.append(match)
            elif frames[-1]['captured_at'] > target+self.TOLERANCE:
                return False  # A missed slot requires a new real round, not a made-up photo.
            else:
                break
        return len(self.frames) < 3 or now-self.frames[-1]['captured_at'] <= 2

    def snapshot(self):
        first = self.frames[0]['captured_at'] if self.frames else 0
        return dict(id=self.serial, count=len(self.frames), seconds=self.elapsed,
                    offsets_s=[round(f['captured_at']-first, 3) for f in self.frames])
