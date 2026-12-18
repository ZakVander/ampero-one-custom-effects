* Wide sweep without a signal: Stab x Comp x Drive x Gate
.include models.lib
.include fuzz_factory.cir
VG gtr 0 PULSE(0 1m 1m 10u 10u 100u 1)
.control
foreach st 0 0.5 0.9
 foreach gt 0 0.05 0.15 0.3 0.6 1
  foreach cp 0 0.25 0.5 1
   foreach dr 0 0.5 1
    alterparam stab_r=$st
    alterparam comp_r=$cp
    alterparam drive_x=$dr
    alterparam gate_r=$gt
    reset
    tran 4u 200m 120m 4u
    meas tran vpp PP v(vw) from=120m to=200m
    echo "RES st=$st gate=$gt comp=$cp drive=$dr vpp=$&vpp"
    destroy all
   end
  end
 end
end
.endc
.end
