* Self-oscillation frequency depending on Drive and Gate (Stab = 0.8, Comp = 0.5).
* f is counted over 4 periods; it only makes sense if vpp > 10 mV.
.include models.lib
.include fuzz_factory.cir
VG gtr 0 PULSE(0 1m 1m 10u 10u 100u 1)
.control
foreach dr 0 0.5 0.9
 foreach gt 0.1 0.5 1
  alterparam stab_r=0.8
  alterparam comp_r=0.5
  alterparam drive_x=$dr
  alterparam gate_r=$gt
  reset
  tran 2u 250m 150m 2u
  meas tran vavg AVG v(vw) from=150m to=250m
  meas tran t1 WHEN v(vw)=vavg RISE=2 from=150m
  meas tran t2 WHEN v(vw)=vavg RISE=6 from=150m
  meas tran vpp PP v(vw) from=150m to=250m
  let f = 4/(t2-t1)
  echo "RES drive=$dr gate=$gt vpp=$&vpp f_Hz=$&f"
  destroy all
 end
end
.endc
.end
