clc;

A_max = 1; % Maximum amplitude x[n] can reach
x = [-A_max, -A_max/2, 0, A_max/2, A_max]; % 5 possible values of x[n]
taps = [-A_max*0.2, -A_max*0.8, -A_max*0.9, A_max*0.7, A_max*0.3]; % Mapping for those 5 values of x[n]. From -A_max to A_max

% Fitting polynomial
degree = length(x) - 1; % degree 4
p = polyfit(x, taps, degree) % Polynomial coefficients (4 to 0)

display('Fitting polynomial obtained: ')
polyout(p, 'x');       % prints the polynomial

Fs = 48000; % Sampling rate
N = 1024; % number of samples
n = 0:1:N; % Sample vector
F = 1000 % Analog signal frequency
f = F/Fs;
A = 0.75*A_max; % Test signal amplitude
x_n = A*sin(2*pi*f*n) % x[n]: test signal
y_n = zeros(1, N); % Holds the output samples

% Processing loop
for i = n+1
  y_n(i) = polyval(p, x_n(i)); % Clip above 1 and below -1 (the pedal's limits)
  if(y_n(i) > 1) y_n(i) = 1;
  elseif (y_n(i) < -1) y_n(i) = -1;
  end
endfor

% Evaluate the polynomial at points i to get f(i). Shows the saturation curve
i = linspace(-1, 1, 1000);
f_i = polyval(p, i) % Evaluated values
% Limit the result to -1..1
for k = 1:length(f_i)
  if(f_i(k) > 1) f_i(k) = 1;
  elseif (f_i(k) < -1) f_i(k) = -1;
  end
endfor

% Plot the polynomial
close;
plot(i, f_i)
xlabel('x[n]');
ylabel('x_dist[n]');

% Plot the signal
t_max = 2/F; % Observation window size (this value shows two periods of x(t))
n_max = ceil(t_max*Fs);

figure;
plot(n, y_n);
xlabel('n');
ylabel('y[n]');
xlim([0 n_max]);
