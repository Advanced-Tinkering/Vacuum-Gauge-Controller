from __future__ import annotations

# Fixed hardware mapping of the Gauge Controller V2.2 PCB.
#
# Each measurement input uses its own ADS1115. The sensor signal is attenuated
# by a 20.0 kOhm / 2.49 kOhm divider referenced to the corresponding external
# signal ground. The ADS1115 measures the divider output differentially against
# that signal ground:
#
#     sensor signal ---- 20.0 kOhm ----+---- AIN0
#                                      |
#                                    2.49 kOhm
#                                      |
#     sensor signal ground -- 2.2 kOhm +---- AIN1
#
# Thus V_DIFF = (V_SIGNAL - V_SIGNAL_GND) * 2.49 / (20.0 + 2.49).
# Reconstruct the external gauge voltage with the reciprocal factor.
MEAS_DIVIDER_TOP_OHM = 20_000.0
MEAS_DIVIDER_BOTTOM_OHM = 2_490.0
VOLTAGE_DIVIDER_RATIO = MEAS_DIVIDER_BOTTOM_OHM / (
    MEAS_DIVIDER_TOP_OHM + MEAS_DIVIDER_BOTTOM_OHM
)
VOLTAGE_DIVIDER_MULTIPLIER = 1.0 / VOLTAGE_DIVIDER_RATIO

# Both ADS1115s are powered from 3.3 V. Gain=1 selects the +/-4.096 V PGA
# full-scale setting. A 10 V gauge signal becomes about 1.107 V differential.
ADS1115_GAIN = 1
ADS1115_FULL_SCALE_V = 4.096
MAX_SENSOR_INPUT_V = 10.0
MAX_ADC_INPUT_AT_10V = MAX_SENSOR_INPUT_V * VOLTAGE_DIVIDER_RATIO

# V2.2 I2C addresses and physical routing.
# U5 / CH1: ADDR=GND -> 0x48; AIN0=CH1_MEAS_ADC, AIN1=CH1_SIG_GND,
#            AIN2=CH1_IDENT_ADC, AIN3 unused.
# U7 / CH2: ADDR=VDD -> 0x49; AIN0=CH2_MEAS_ADC, AIN1=CH2_SIG_GND,
#            AIN2=CH2_IDENT_ADC, AIN3 unused.
ADS1115_ADDRESSES = (0x48, 0x49)

# Logical channels exposed by ADS1115Source/DualSimulator. Measurement channels
# 0/1 are differential AIN0-AIN1 on U5/U7. Identification channels 2/3 are
# single-ended AIN2 on U5/U7.
MEAS_ADC_CHANNELS = (0, 1)
IDENT_ADC_CHANNELS = (2, 3)

# Gauge-identification divider/pull-up network.
IDENT_PULLUP_OHM = 18_000.0
IDENT_SUPPLY_V = 3.3

# I2C / GPIO. On V2.2 TMP112 ADD0 is tied to SCL, selecting address 0x4B.
TMP112_ADDRESS = 0x4B
FAN_GPIO = 18
BUZZER_GPIO = 19
# UART5 RTS output used by dtoverlay=uart5,rs485 for RS485 DE control.
RS485_RTS_GPIO = 15

# UARTs after dtoverlay=uart3 and dtoverlay=uart5
DEFAULT_SERIAL_DEVICES = (
    "/dev/ttyAMA3",
    "/dev/ttyAMA5",
)
