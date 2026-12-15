# Reference workbook format

User-supplied Excel reference workbooks are intentionally excluded from the repository.

A reference workbook needs a worksheet with these columns near the top:

| # | Start | End | Character name | Text |
|---|-------|-----|----------------|------|
| 1 | 00:00:00,000 | 00:00:01,200 | Speaker 1 | Hello world |

- `Start` and `Text` are required.
- `End` is recommended; if absent, it defaults to the start value.
- `Character name` is optional; `Speaker`, `Character`, and other common aliases are recognized.
- Common Start/End/Text aliases are also supported.
- Headers may appear within the first 15 rows.

For the optional extended regression test, place your own copy at `examples/Askin_Gucu_Ep01.xlsx`. The test skips cleanly when this private fixture is not present.
