clc;

A_max = 1; %Amplitud maxima alcanzable por x[n]
x = [-A_max, -A_max/2, 0, A_max/2, A_max]; % 5 posibles valores de x[n]
taps = [-A_max*0.2, -A_max*0.8, -A_max*0.9, A_max*0.7, A_max*0.3]; %Mapeo para esos 5 valores de x[n]. Van de -A_max a A_max

%Polinomio de ajuste
grado = length(x) - 1; % grado 4
p = polyfit(x, taps, grado) %Coeficientes del polinomio (4 a 0)

display('Polinomio de ajuste obtenido: ')
polyout(p, 'x');       % muestra el polinomio en pantalla

Fs = 48000; %Frecuencia de muestreo
N = 1024; %numero de muestras;
n = 0:1:N; %Vector de muestras
F = 1000 %Frecuencia de la señal analogica
f = F/Fs;
A = 0.75*A_max; %Amplitud de señal de prueba
x_n = A*sin(2*pi*f*n) %x[n]: señal de prueba
y_n = zeros(1, N); %Contiene las muestras que pasan en la parte positiva

%Loop de procesamiento
for i = n+1
  y_n(i) = polyval(p, x_n(i)); %Sin saturación por arriba de 1 y debajo de -1 (limites de la pedalera)
  if(y_n(i) > 1) y_n(i) = 1;
  elseif (y_n(i) < -1) y_n(i) = -1;
  end
endfor

%Evaluo el polinomio en en i puntos para obtener f(i). Permite ver la curva de saturacion
i = linspace(-1, 1, 1000);
f_i = polyval(p, i) %Valores i evaluados
%Limito el resultado a -1 a 1
for k = 1:length(f_i)
  if(f_i(k) > 1) f_i(k) = 1;
  elseif (f_i(k) < -1) f_i(k) = -1;
  end
endfor

%Grafico el polinomio
close;
plot(i, f_i)
xlabel('x[n]');
ylabel('x_dist[n]');

%Grafico la señal
t_max = 2/F; %Tamaño de ventana de observacion (se pone este valor para observar dos periodos de x(t))
n_max = ceil(t_max*Fs);

figure;
plot(n, y_n);
xlabel('n');
ylabel('y[n]');
xlim([0 n_max]);
