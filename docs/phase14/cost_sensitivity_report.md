# Cost sensitivity (Track D FLOW_TOP, k=4/hold=5)

 cost_rt  bps_rt     cum  sharpe    dd  fees
       0     0.0 1117.51   1.395 87.28 0.000
      10    10.0  944.56   1.328 88.01 0.153
      20    20.0  796.15   1.262 88.69 0.307
      50    50.0  465.80   1.061 90.52 0.768
     100   100.0  162.76   0.727 92.94 1.535
     200   200.0  -43.44   0.059 96.08 3.070
     300   300.0  -87.86  -0.609 98.64 4.605
     400   400.0  -97.40  -1.277 99.64 6.140

Break-even: {'cost_rt': 200, 'bps_rt': 200.0, 'cum': -43.44, 'sharpe': 0.059, 'dd': 96.08, 'fees': 3.07} (round-trip bps).
Survives realistic TSE 120bps+40bps slip (cum +162%@100bps, fails only >=200bps). BUT random-topk max +281% and REV +59% show the return level is reachable by noise + beta.
