# Statistical significance

 strategy  sharpe  boot_lo  boot_hi  boot_p_pos
lgbm_LONG   0.626   -0.436    1.639       0.878
 xgb_LONG   1.049    0.013    2.058       0.977
 FLOW_TOP   0.868   -0.146    1.825       0.957
    PAIRS  -0.094   -1.386    1.045       0.443
       EW   0.768   -0.272    1.819       0.927
       IV   0.637   -0.409    1.672       0.897
       MV   0.259   -0.767    1.304       0.699
      HRP   0.411   -0.635    1.467       0.798

- XGB: p(sharpe>0)=0.977, FLOW: 0.957 — nominally significant.
- Multiple testing: ~30+ configs across 9 tracks; best-of picks inflate. Random-topk sweep: mean -31.5, sd 83.6, max +281: a +343% print sits ~4.5sd out but inside the reachable tail given beta concentration.
- DSR/PBO infeasible without archived trial grid; treat nominal p-values as UPPER bounds on significance.
