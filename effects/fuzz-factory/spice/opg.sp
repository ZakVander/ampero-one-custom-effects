* DC: Vce of Q2 and Q3 depending on Gate and Stab
.include models.lib
.include fuzz_factory.cir
VG gtr 0 DC 0
.control
foreach st 0 0.9
 foreach gt 0 0.05 0.15 0.3 0.6 1
  alterparam stab_r=$st
  alterparam gate_r=$gt
  reset
  op
  let vce2 = v(c2)-v(vp)
  let vce3 = v(c3)-v(e3)
  echo "OP st=$st gate=$gt vp=$&v(vp) vce2=$&vce2 vce3=$&vce3 ic3=$&@q3[ic]"
  destroy all
 end
end
.endc
.end
