## `control-plane`
* Hard cap: `<= 750` righe `ruff(100)`, `<= 42` KB (`<= 780/44` KB solo dichiarativo AST `max_cc <= 3`, `zero_io`).
* Includi `# [ROLE]`, docstring e `__all__` nei moduli di produzione; `0` SCC.
