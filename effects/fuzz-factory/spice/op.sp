* Punto de operacion en DC con las perillas a la mitad
.include modelos.lib
.include fuzz_factory.cir
VG gtr 0 DC 0
.control
op
print v(vp) v(c1) v(b1) v(b2) v(c2) v(e3) v(c3) v(vw)
print @q1[ic] @q2[ic] @q3[ic] i(vbat)
.endc
.end
