"""Only here: Tesseract in place of Windows' recognition, to find mistakes in the scripts."""
import subprocess, tempfile, os, csv, io
class Fake:
    max_dim = 10000
    def __init__(self, lang, tag): self.lang, self.language = lang, tag
    def fit(self, img): return img
    async def read_bytes_async(self, data):
        with tempfile.NamedTemporaryFile(suffix=".bmp", delete=False) as f: f.write(data)
        out = subprocess.run(["tesseract", f.name, "-", "-l", self.lang, "--psm", "11", "tsv"], capture_output=True, text=True).stdout; os.unlink(f.name)
        lines, key = [], None
        for r in csv.DictReader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE):
            if r["level"] != "5" or not (r["text"] or "").strip(): continue
            k = (r["block_num"], r["par_num"], r["line_num"])
            if k != key: lines.append([]); key = k
            lines[-1].append((r["text"], tuple(float(r[a]) for a in ("left", "top", "width", "height"))))
        return "\n".join(" ".join(t for t, _ in l) for l in lines), lines
