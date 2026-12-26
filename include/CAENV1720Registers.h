/// \file CAENV1720Registers.h
/// Register addresses and run-mode codes of the CAEN V1720 8-channel 12-bit 250 MS/s digitizer.
///
/// Addresses are offsets from the board's VME base address. Registers named CHN_* are
/// per-channel: the address for channel n is the listed address + n*0x100.
/// Bit-field descriptions follow the V1720 manual as far as they are used by CAENV1720.cpp.

#ifndef CAENV1720REGISTERS_H
#define CAENV1720REGISTERS_H 1

/// Start mode of digitizer V1720 (value of bits [1:0] of the acquisition control register ACQ_CON).
///
/// REG_CON: start run by register write access.
/// SIN_CON: run is controlled by the level of the S-IN front-panel input.
/// FIRST_TRIG_CON: run is started by the first input trigger.
///                 This trigger does not start recording of the event.
/// MULTI_SYNC: value 0b11 of the field (not used by this program).
enum V1720_RUNMODE {
    REG_CON = 0x0,
    SIN_CON = 0x1,
    FIRST_TRIG_CON = 0x2,
    MULTI_SYNC = 0x3
};
// Note that forward declaration of enum is not allowed in C++

/// Important registers for using CAEN V1720 board.
enum V1720_REG {

    // ---- local trigger ----

    /// [11:0] trigger threshold for ch n (address + n*0x100). LSB = input range / 12 bit.
    CHN_TRIG_THRESH = 0x1080,

    /// [11:0] signal must stay across the threshold for N samples (at least 4 samples)
    /// to issue a local trigger.
    CHN_NSAMP_OVER_THRESH = 0x1084,

    // ---- channel n status ----

    /// [0] local memory full, [1] memory empty, [2] 1 = DAC busy, 0 = DAC updated, [5] 1 = buffer free error.
    CHN_STATUS = 0x1088,

    /// [10:0] number of occupied buffers.
    CHN_BUFF_OCP = 0x1094,

    // ---- channel n DAC and ADC ----

    /// [15:0] DC offset (DAC) in the +/-1 V range. Wait for CHN_STATUS bit 2 to clear after writing.
    CHN_DAC = 0x1098,

    /// T.B.D.
    CHN_ADC = 0x109C,

    // ---- firmware versions ----

    /// Channel n AMC firmware: the firmware of the ADC advanced mezzanine card (one per channel).
    AMC_FW = 0x108C,

    /// ROC firmware: the firmware of the main board FPGA that manages communication.
    /// [7:0]   Minor revision number
    /// [15:8]  Major revision
    /// [31:16] Firmware revision date (Y/M/DD)
    ROC_FW = 0x8124,

    // ---- channel configuration (common to all channels) ----

    /// [19:16] zero suppression, 0000 = no zero suppression
    /// [11] 0 = pack2.5 disabled
    /// [6] 0 = trigger output over threshold, 1 = under threshold
    /// [4] 0 = memory random access, 1 = memory sequential access (need sequential)
    /// [3] 0 = disable test pattern generation
    /// [1] 0 = trigger overlapping disabled
    CH_CONFIG = 0x8000,

    /// Writing a 1 to a bit sets the corresponding bit of CH_CONFIG.
    CH_CONFIG_BIT_SET = 0x8004,

    /// Writing a 1 to a bit clears the corresponding bit of CH_CONFIG.
    CH_CONFIG_BIT_CLR = 0x8008,

    /// [7:0] enabled channels store samples. Cannot be changed during acquisition.
    CH_ENABLE_MASK = 0x8120,

    // ---- event organization ----

    /// [3:0] buffer code: the memory is divided into 2^code buffers;
    /// each buffer then holds 1024*1024/2^code samples per channel.
    BUFFER_ORG = 0x800C,

    /// [11:0] free the first N buffer blocks.
    BUFFER_FREE = 0x8010,

    /// [31:0] 0 = disabled; otherwise the event is forced to be 4*N samples (2*N 32-bit words).
    CUSTOM_SIZE = 0x8020,

    /// [31:0] number of post trigger samples is 4 * value of this register.
    /// (CAENV1720::ConfigBuffer writes post_trig_sample/4 - 10.)
    POST_TRIG_SETTING = 0x8114,

    /// [31:0] number of events stored and ready for readout.
    EVT_STORED = 0x812C,

    /// [31:0] number of 32-bit words of the next event.
    EVT_SIZE = 0x814C,

    /// [7:0] number of complete events to be transferred in one block transfer (BLT).
    BLT_EVT_NUM = 0xEF1C,

    // ---- acquisition control ----

    /// [3] 0 = count accepted triggers, 1 = count all triggers
    /// [2] 0 = acquisition STOP, 1 = acquisition RUN
    /// [1:0] run mode (V1720_RUNMODE): 00 = register controlled, 01 = S-IN controlled,
    ///       10 = first trigger controlled, 11 = --
    ACQ_CON = 0x8100,

    /// [8] 1 = board ready for acquisition, 0 = not ready
    /// [7] 0 = PLL loss of lock, [6] 1 = PLL bypass mode
    /// [5] 0 = internal clock source
    /// [4] 1 = event full, [3] 1 = event ready, [2] 0 = run off
    ACQ_STATUS = 0x8104,

    /// Any write access performs a software reset (all registers back to default).
    SOFT_RESET = 0xEF24,

    /// Any write access clears the event buffers.
    SOFT_CLEAR = 0xEF28,

    // ---- global trigger and output ----

    /// Write access generates a software trigger.
    SOFT_TRIGGER = 0x8108,

    /// [31] 0 = software trigger disabled, [30] 0 = external trigger disabled
    /// [26:24] local trigger coincidence (majority) level
    /// [23:20] local trigger coincidence window
    /// [7:0] 0 = channel n local trigger disabled
    TRIG_SRC_MASK = 0x810C,

    /// Determines which sources produce TRIG_OUT on the front panel:
    /// [31] software, [30] external, [7:0] channel n local trigger; 0 = disabled.
    FRONT_PANEL_TRIGOUT = 0x8110,

    // ---- front panel ----

    /// Readout and setting of the IO levels of the front-panel LVDS connector.
    FRONT_PANEL_IODATA = 0x8118,

    /// [15] 0 = normal, 1 = IO test mode; [14] 1 = TRIG-OUT test mode
    /// [9] pattern in event header: 1 = latched with external trigger, 0 = internal trigger
    /// [7:6] 00 = general purpose IO
    /// [5:2] 0 = LVDS IO 15..12 (11..8, and so forth) are inputs, 1 = outputs
    /// [1] 0 = panel outputs (TRIG_OUT, CLKOUT) enabled, 1 = outputs in high impedance
    /// [0] 0 = TRIG/CLK are NIM level, 1 = TTL levels
    /// CAENV1720::ConfigFPIO also sets bit [8] and bits [22:21]; see there.
    FRONT_PANEL_IOCON = 0x811C,

    // ---- zero suppression time and threshold for channel n ----

    CHN_ZS_THRESH = 0x1024,
    CHN_ZS_NSAMP = 0x1028,

    // ---- VME interface ----

    /// Mainly interrupts on the VME bus.
    VME_CONTROL = 0xEF00,

    /// BERR, output buffer, event ready, etc.
    VME_STATUS = 0xEF04,

    /// Same address as ROC_FW.
    FPGA_FIRMWARE_REV = 0x8124,

    /// [15:8] memory size, [7:0] board type, 0x03 = V1720.
    BOARD_INFO = 0x8140,

    BOARD_ID = 0xEF08,
};

#endif
