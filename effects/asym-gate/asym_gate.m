clc;
% Script that simulates how the intended effect works
% The effect can take two forms:
% a) An asymmetric gate
% b) An octave-up generator

Fs = 48000; % Sampling rate
A_max = 1; % Maximum level x[n] can reach
th_1 = A_max/2; % Threshold for the positive half-cycle. Below it nothing is amplified
th_2 = -A_max/2; % Threshold for the negative half-cycle. Above it nothing is amplified

% Check that the thresholds are valid
if(th_1 > A_max) th_1 = A_max;
elseif (th_1 < 0) th_1 = 0;
end

if(th_2 < -A_max) th_2 = -A_max;
elseif (th_2 > 0) th_2 = 0;
end

N = 1024; % number of samples
n = 0:1:N; % Sample vector
F = 1000 % Analog signal frequency
f = F/Fs;
A = 0.75*A_max; % Test signal amplitude
x_n = A*sin(2*pi*f*n) % x[n]: test signal
y1_n = zeros(1, N); % Holds the samples that pass on the positive side
y2_n = y1_n; % Holds the samples that pass on the negative side

agressive = false; % When false, subtracts the thresholds from y1_n and y2_n to reduce the aliasing that will be generated

% Processing loop
for i = (n+1) % Shifted because of how these vectors are indexed
  if(x_n(i) > th_1) % Is the sample above the positive threshold?
    y1_n(i) = ifelse(agressive, x_n(i), x_n(i)-th_1);
    y2_n(i) = 0;
  elseif (x_n(i) < th_2) % Is the sample below the negative threshold?
    y1_n(i) = 0;
    y2_n(i) = ifelse(agressive, x_n(i), x_n(i)-th_2);
  else % Between th_2 and th_1: the sample does not pass
    y1_n(i) = 0;
    y2_n(i) = 0;
  end
endfor

ygated_n = y1_n + y2_n; % Gated signal (thresholds th_1 and th_2)

% Now a signal is made by adding both, but inverting y2_n ("doubling the frequency")
yoct_n = y1_n - y2_n;

hold on;

t_max = 2/F; % Observation window size (this value shows two periods of x(t))
n_max = ceil(t_max*Fs);

hold on;
plot(n, ygated_n)
plot(n, yoct_n)

legend('Gated', 'Octave up')
xlabel('n');
ylabel('y[n]');

xlim([0 n_max]);
