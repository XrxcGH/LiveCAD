# Requirements and research

Limits of a field, client, or competition are not built in. Never fill one in from memory. They come from the person, a document they give you, or the official source their request points to.

- **Look things up at the same time.** One or two facts yourself. For more, give each topic to its own `live-cad:researcher` agent, all in one message: two or three for a mechanism, about six for a whole machine. Tell each the exact facts, where to look first, and what the others look up, so that no two read the same pages. Each brings back number, unit, document, version, and page or section. What it did not find is a question for the person. With no agent tool, search and open all the pages in one message.
- **Use the official document**: manual, standard, drawing, or data sheet, newest version and corrections. Other pages only help find it. Ask WebFetch for the numbers you need, with the line they stand in. Read pages of a saved PDF only for a drawing or what the text does not give, and never convert a whole one. Confirm a number the design rests on in a second place.
- **Have it read twice** for a whole machine: when the answers are in, one more researcher (with no agent tool, you) opens the documents again for the numbers that set the main sizes, limits, and loads, and tries to prove each wrong. Lay out meanwhile, and build on them once confirmed.
- **Write them down** in `requirements.md` beside the model, in these three tables, and the numbers also as named constants in a module that the parts import. The project report reads the tables, so keep the heads. Give the file a title, one line on the project, and a heading above each table. Keep cells short, write units like `N·m`, and put a long calculation below its table. The source is a document and its page, "the person" with the date, or the calculation. A line without a source is an open question. `Result` is `met`, `not met`, or `not checked`.

  ```markdown
  # Winch
  A winch that lifts 20 kg.

  ## Requirements
  | Requirement | Value | Source | Check | Result |
  | --- | --- | --- | --- | --- |
  | Output torque | 40 N·m | The person, 2026-03-02 | Strength study of the output shaft | met |

  ## Documents
  | Document | Version | Place | Address | Used for |
  | --- | --- | --- | --- | --- |
  | Motor data sheet | Rev. C | Page 4 | https://example.com/motor.pdf | Shaft and mounting holes |

  ## Decisions
  | Decision | Why |
  | --- | --- |
  | Two spur stages | One stage of 12:1 would need a 220 mm gear |
  ```
- **Two sources that disagree** are a question too.
- **Check them.** What `require` can measure goes into the script with it, under the same name as in the table: every build says which is broken, and the report takes its result from there. Check the others with `run` after a change that could break one. Say which you cannot check.
