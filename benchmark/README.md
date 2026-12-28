# benchmark

Measures search quality on your own library, so that a change to chunking, ranking or the
embedding model can be compared with what was there before.

```bash
cp benchmark/questions.example.json benchmark/questions.json   # then write your own
docker compose run --rm -v ./benchmark:/benchmark:ro psi benchmark /benchmark/questions.json
```

`questions.json` is git-ignored, since it says what is in your library. It is a list of
questions, each with the papers a good search should find:

- `doi:10.1063/1.4939752`, `arxiv:2512.10059`, or `title:` and part of the title for a paper
  with neither. Papers not in the library are reported and ignored.
- List every paper that answers the question, not just the best one. A good result from a
  paper you left out counts as a miss.
- For a question that one passage answers, add `"pages": [12]`: the PDF pages with the answer,
  counted from 1. Only passages on those pages then count, which is a much harder test.
- Write the questions as you would ask them, and choose the papers before looking at what the
  search returns.

The output compares semantic-only search, hybrid search, and hybrid search with the reranker:
the rank of the first correct passage for each question, then averages. Questions with and
without pages are averaged separately. With a few dozen questions, a difference of
a few points can be chance. The reference-list figure uses the same detector that hybrid
search filters with, so it cannot show references the detector misses.
