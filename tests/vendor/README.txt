Vendored KaTeX bundles for the offline property tests (tests/test_properties.py),
rendered via dukpy. MIT License, Copyright (c) 2013--2025 Khan Academy and
contributors. https://github.com/KaTeX/KaTeX

katex-0.16.25.min.js  -- PARITY GATE (primary)
  The bundle Obsidian 1.14.5 shipped; every pipeline math span must render
  with throwOnError=true, 0 throws.
  Source: https://github.com/KaTeX/KaTeX/releases/tag/v0.16.25 (katex.tar.gz,
  dist/katex.min.js)
  sha256(katex.min.js): 76d534cf1167067008fca12c4e903fc44cf8cfda8c5279c318d1f78cd90b086e

katex-0.19.1.min.js  -- FORWARD-COMPAT PROBE (marker: forward_compat)
  Current upstream KaTeX. Obsidian 1.15.1 no longer exposes the bundled KaTeX
  version in its asar, so the next-version behaviour is unknown and probed
  against this bundle: a span that throws on 0.19.1 but NOT on 0.16.25 is a
  new-throw regression and fails the test. Spans throwing on both are already
  the parity gate's business.
  Source: https://github.com/KaTeX/KaTeX/releases/download/v0.19.1/katex.tar.gz
  sha256(katex.tar.gz):  751e29ffb0c5bc184f08692a0aa905ff86a59ced07f635a27e72a7b7bc53036c
  sha256(katex.min.js):  fa140498b8cfc8302cbe5e7cb1bdbc1f952bc38b3fa258ede09e73edbf9a74bc
  (the v0.19.1 tarball unpacks the dist/ contents at the archive root;
  katex/katex.min.js was copied here unchanged)
