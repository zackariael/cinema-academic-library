# Test report

Repository: http://127.0.0.1:8787/plugins.min.json
Date: 2026-12-13T05:40:57.685Z
Runtime: Node v22.23.5 emulating LNReader initPlugin/fetchApi

Checks passed: 112, failed: 0. Requests: 27. Time: 0.1s.
Books fully OK: 5/5. Chapters tested: 20.

| Book | Chapters | Tested (n:chars) | OK |
|---|---|---|---|
| اختبار النص العربي | 3 | 1:4242, 2:8426, 3:2852 | ✓ |
| Test DOCX | 2 | 1:8171, 2:8171 | ✓ |
| Test EPUB | 3 | 1:8249, 2:8249, 3:8249 | ✓ |
| Test TXT français | 6 | 1:6138, 2:10396, 3:1921, 4:10396, 5:1921, 6:4116 | ✓ |
| Test PDF | 6 | 1:9865, 2:1182, 3:9881, 4:1182, 5:9890, 6:1166 | ✓ |

No failures.
