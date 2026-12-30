# Solution patches

solve.sh applies reference.patch by default and alt_impl.patch when
ALT=1 is set. Both patches touch the same four evolution modules and
use genuinely different algorithms. The reference router searches
Pareto labels over elapsed minutes and state of charge. The
alternative router runs Dijkstra search over whole-percent state of
charge buckets, with a table driven dispatch handler and per-bay
sorted interval lists in the scheduler. apply_patch.py applies either
patch with only the Python standard library, so the slim container
needs no version control or patch binary.
