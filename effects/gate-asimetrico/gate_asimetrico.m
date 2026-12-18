clc;
%Script en el que se simula el funcionamiento del efecto querido
%El efecto puede tomar dos formas:
%a) Un gate asumetrico
%b) Un generador de octava hacia arriba

Fs = 48000; %Frecuencia de muestreo
A_max = 1; %Nivel maximo alcanzable por x[n]
th_1 = A_max/2; %Umbral para semiciclo positivo. Por debajo de el no se amplifica
th_2 = -A_max/2; %Umbral para semiciclo negativo. Por arriba de el no se amplifica

%Verificacion de valor valido de umbrales
if(th_1 > A_max) th_1 = A_max;
elseif (th_1 < 0) th_1 = 0;
end

if(th_2 < -A_max) th_2 = -A_max;
elseif (th_2 > 0) th_2 = 0;
end

N = 1024; %numero de muestras;
n = 0:1:N; %Vector de muestras
F = 1000 %Frecuencia de la señal analogica
f = F/Fs;
A = 0.75*A_max; %Amplitud de señal de prueba
x_n = A*sin(2*pi*f*n) %x[n]: señal de prueba
y1_n = zeros(1, N); %Contiene las muestras que pasan en la parte positiva
y2_n = y1_n; %Contiene las muestras que pasan en la parte negativa

agressive = false; %Bool que permite restar (en false) los umbrales sobre y1_n y y2_n para reducir el aliasing que se generará

%Loop de procesamiento
for i = (n+1) %Se aplica shift por el direccionamiento de estos vectores
  if(x_n(i) > th_1) %Se identifica si la muestra está por arriba del umbral positivo
    y1_n(i) = ifelse(agressive, x_n(i), x_n(i)-th_1);
    y2_n(i) = 0;
  elseif (x_n(i) < th_2) %Se identifica si la muestra está por abajo del umbral negativo
    y1_n(i) = 0;
    y2_n(i) = ifelse(agressive, x_n(i), x_n(i)-th_2);
  else %Entre th_2 y th_1: No se deja pasar la muestra
    y1_n(i) = 0;
    y2_n(i) = 0;
  end
endfor

ygated_n = y1_n + y2_n; %Señal con gate (umbrales th_1 y th_2)

%Ahora se genera una señal sumando ambas, pero invirtiendo y2_n "duplicando la frecuencia"
yoct_n = y1_n - y2_n;

hold on;

t_max = 2/F; %Tamaño de ventana de observacion (se pone este valor para observar dos periodos de x(t))
n_max = ceil(t_max*Fs);

hold on;
plot(n, ygated_n)
plot(n, yoct_n)

legend('Gated', 'Octave up')
xlabel('n');
ylabel('y[n]');

xlim([0 n_max]);
