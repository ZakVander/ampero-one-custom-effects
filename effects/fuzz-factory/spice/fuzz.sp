* Respuesta a una nota (196 Hz) sin oscilacion (Stab = 0), perillas a la mitad
.include modelos.lib
.include fuzz_factory.cir
VG gtr 0 SIN(0 {amp} 196)
.param amp=0.1
.control
foreach a 0.01 0.1 0.5
 alterparam amp=$a
 reset
 tran 5u 200m 100m 5u
 meas tran vpp PP v(vw) from=100m to=200m
 meas tran vmax MAX v(vw) from=100m to=200m
 meas tran vmin MIN v(vw) from=100m to=200m
 fourier 196 v(vw)
 echo "RES amp=$a vpp=$&vpp max=$&vmax min=$&vmin"
 destroy all
end
.endc
.end
