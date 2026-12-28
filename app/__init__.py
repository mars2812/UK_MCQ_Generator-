"""UK MCQ Studio. Force UTF-8 for console output so characters such as the non-breaking hyphen (U+2011) can never crash a job on Windows."""
import sys
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
