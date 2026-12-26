/// \file CAENV1720.h
/// Declares CAENV1720, the control class of the CAEN V1720 8-channel 12-bit 250 MS/s digitizer.
///
/// The settings are held in a CAENV1720Parameter object (filled from the configuration file);
/// the constructor resets the board and writes those settings to the registers listed in
/// CAENV1720Registers.h. The Set/Enable methods update the parameter object and the register;
/// most Get/...Enabled methods read the register back from the board.
/// Event data are read out of the board's FIFO with ReadFIFO.

#ifndef LINUX
    #define LINUX
#endif

#ifndef DIGITIZERV1720_H
#define DIGITIZERV1720_H 1

#include <cstdint>

#include "CAENVMElib.h"
#include "CAENVMEtypes.h"

#include "VMEBoard.h"

#include "CAENV1720Parameter.h"

/// Digitizer class providing necessary definition of registers, and access and control of registers.
///
/// Channel arguments i are channel numbers 0-7. Some methods take i modulo 8, others use it as is
/// (see the implementation); callers should pass valid channel numbers.
class CAENV1720 : public VMEBoard<CAENV1720Parameter> {

public:

    // ---- constructor and destructor ----

    /// Constructor. Resets the board and writes all settings from the V1720 parameter object
    /// to the registers. h is the CAENVMElib handle of the link the board is on.
    CAENV1720(int32_t h, CAENV1720Parameter p = CAENV1720Parameter());

    /// Destructor. Nothing to free.
    ~CAENV1720();

    // ---- firmware versions ----

    /// Returns the board's ROC (main FPGA) firmware version register.
    uint32_t GetROCFirmware();

    /// Returns the AMC (channel mezzanine) firmware version register of channel i.
    uint32_t GetChannelAMCFirmware(uint32_t i);

    // ---- local channel settings of channel n ----

    /// Set threshold.
    ///
    /// First argument is channel number and second is threshold. Threshold is a 12-bit number.
    void SetThreshold(int i, uint32_t th);

    /// Returns threshold (read from the register).
    uint32_t GetThreshold(int i);

    /// Time above/below threshold.
    ///
    /// First argument is channel number and second is number of samples above the threshold
    /// (12-bit) needed to issue a local trigger.
    void SetTimeCrossThreshold(int i, uint32_t nsamp);

    /// Return current setting for time above/below threshold for local trigger.
    uint32_t GetTimeCrossThreshold(int i);

    // ---- DC offset of channel n ----

    /// DC offset. First arg is channel number and second is DC offset in 16-bit number.
    /// Waits until the DAC reports that it has been updated, at most DAC_TIMEOUT_MS; after
    /// that the board status is set to -1 and a message is queued (see GetMessage).
    void SetDAC(int i, uint32_t a);

    /// Returns 16-bit DC offset.
    uint32_t GetDAC(int i);

    /// Returns true if the DAC of channel i has been updated (is not busy).
    /// If argument is not in [0,7], it will check all channels and return false if at least one
    /// channel is not ready.
    bool DACUpdated(int i = -1);

    // ---- channel global configurations ----

    /// If true will enable trigger over threshold. Otherwise it will be trigger under threshold.
    void EnableTrigOverThresh(bool t);

    /// Check the status of trigger over/under threshold. Returns true for over threshold.
    bool TrigOverThreshEnabled();

    /// If true, enables trigger overlap.
    void EnableTrigOverlap(bool t);

    /// Check if trigger overlap is enabled.
    bool TrigOverlapEnabled();

    /// If true, enables channel in the first argument for data acquisition.
    /// Stops the board first if it is running.
    void EnableChannel(int i, bool e);

    /// Check if channel in the argument is enabled.
    bool ChannelEnabled(int i);

    /// Enable/disable channels by writing the enable mask (bits [7:0]) directly.
    void SetChannelEnableMask(uint32_t);

    /// Get number of channels enabled.
    int GetNChannelEnabled();

    // ---- event organization ----

    /// Sets number of pre-trigger and post-trigger samples (rounded down to multiples of 4),
    /// recomputes the buffer code and writes the buffer registers.
    void SetSample(uint32_t pre, uint32_t post);

    /// Returns pre-trigger sample.
    uint32_t GetPreSample();

    /// Returns post-trigger sample.
    uint32_t GetPostSample();

    /// Returns the buffer code (written to BUFFER_ORG) currently stored in the parameter object.
    uint32_t GetBufferCode();

    /// If enabled, custom-sized event can be acquired (not necessarily 2^n samples).
    void EnableCustomSize(bool e);

    /// Returns the value in the custom size register.
    uint32_t GetCustomSize();

    /// Access VME and returns number of events currently stored.
    uint32_t GetNEvtStored();

    /// Get event size in byte. Useful for reading out into a char* array.
    /// Includes header and all channels.
    uint32_t GetTotalSizeInByte();

    /// Returns event size in number of 32-bit words.
    /// Includes header and all channels.
    uint32_t GetTotalSizeInWord();

    /// Get number of digitizer samples in each event.
    /// Sample size considers all enabled channels.
    uint32_t GetEvtSizeInSamp();

    /// Get event size in byte, all enabled channels, without the event header.
    uint32_t GetEvtSizeInByte();

    /// Returns event size in number of 32-bit words, all enabled channels, without the event header.
    uint32_t GetEvtSizeInWord();

    /// Max number of events to read out in BLT transfer.
    void SetEvtNumberBLT(uint32_t s);

    /// Accesses FIFO event buffer to read out.
    /// First argument is address to store output. Second argument is bytes to read.
    /// Returns bytes read, or 0 if no event is ready, the transfer failed, or the data does not
    /// start with an event header.
    uint32_t ReadFIFO(uint32_t*, uint32_t);

    // ---- acquisition control ----

    /// Writes the run mode to the acquisition control register (also stops the run and sets
    /// "count all triggers") and stores it in the parameter object.
    void SetRunMode(V1720_RUNMODE rm);

    /// Returns the run mode stored in the parameter object.
    V1720_RUNMODE GetRunMode();

    /// Waits until the board is ready, then starts acquisition with the stored run mode.
    /// If the board is not ready within READY_TIMEOUT_MS it is not started: the board status
    /// is set to -1 and a message is queued (see GetMessage).
    void StartBoard();

    /// Start board using specified run mode.
    void StartBoard(V1720_RUNMODE rm);

    /// Stop acquisition.
    void StopBoard();

    /// Returns true if board is running.
    bool Running();

    /// Returns true if the board is ready for acquisition.
    bool BoardReady();

    /// Returns true if there is at least one event ready for readout.
    bool EventReady();

    /// Returns true if event buffer is full.
    bool EventFull();

    // ---- re-initialize ----

    /// Resets all registers to factory default value and waits until the board is ready
    /// (at most READY_TIMEOUT_MS; on timeout the status is set to -1 and a message queued).
    void Reset();

    /// Clears the event buffers and waits until the board is ready
    /// (at most READY_TIMEOUT_MS; on timeout the status is set to -1 and a message queued).
    void SWClear();

    // ---- trigger source for data acquisition ----

    /// Triggers the board via software. Does nothing if enable software trigger is false.
    void SWTrigger();

    /// Enables/disables the software trigger as a trigger source.
    void EnableSoftTrig(bool e);

    /// Enables/disables the external (front-panel TRG-IN) trigger as a trigger source.
    void EnableExtTrig(bool e);

    /// Enables/disables the local (self) trigger of channel i as a trigger source.
    void EnableLocalTrig(int i, bool e);

    /// Writes the trigger source mask register (see TRIG_SRC_MASK) directly.
    void SetTrigSrcMask(uint32_t);

    /// Returns true if the software trigger is enabled (read from the register).
    bool SoftTrigEnabled();

    /// Returns true if the external trigger is enabled (read from the register).
    bool ExtTrigEnabled();

    /// Returns true if the local trigger of channel i is enabled (read from the register).
    bool LocalTrigEnabled(int i);

    // ---- front panel trigger output ----

    /// Enables/disables propagating the software trigger to the front-panel TRG-OUT.
    void EnableFPSWTrigOut(bool e);

    /// Returns true if software triggers are propagated to TRG-OUT.
    bool FPSWTrigOutEnabled();

    /// Enables/disables propagating the external trigger to the front-panel TRG-OUT.
    void EnableFPExtTrigOut(bool e);

    /// Returns true if external triggers are propagated to TRG-OUT.
    bool FPExtTrigOutEnabled();

    /// Enables/disables propagating the local trigger of channel i to the front-panel TRG-OUT.
    void EnableFPLocalTrigOut(int i, bool e);

    /// Returns true if local triggers of channel i are propagated to TRG-OUT.
    bool FPLocalTrigOutEnabled(int i);

    /// Writes the front-panel trigger output mask register (see FRONT_PANEL_TRIGOUT) directly.
    void SetFPTrigOutMask(uint32_t);

    // ---- front-panel output ----

    /// Sets the front-panel logic level: true for TTL, false for NIM.
    void SetLogicTTL(bool);

    /// Returns true if the front-panel logic level is TTL (read from the register).
    bool GetLogicTTL();

    /// Sets the direction of all LVDS front-panel IOs: true for output, false for input.
    void SetLVDSDirection(bool output);

    /// Returns true if all LVDS front-panel IOs are outputs (read from the register).
    bool GetLVDSDirection();

    /// Longest wait for the board to report ready (ACQ_STATUS bit 8: PLL and ADCs
    /// synchronised), in ms. It normally takes a few ms.
    static const int READY_TIMEOUT_MS = 2000;

    /// Longest wait for a channel DAC to finish updating (channel status bit 2), in ms.
    static const int DAC_TIMEOUT_MS = 1000;

private:

    /// number of maximum channels.
    static const int Nchan = 8;

    /// Waits until BoardReady(), at most READY_TIMEOUT_MS. Returns false on timeout, after
    /// setting the status to -1 and queueing a message naming `caller`.
    bool WaitBoardReady(const char* caller);

    /// This method calls all Config*** methods to update register with value specified by param
    /// member variable.
    void Initialize();

    /// Sets local channel related registers at once using public set-methods.
    ///
    /// This function is private so that nobody calls it after initialization.
    /// Subsequent changes should be done via set functions.
    /// Related registers are local channel threshold, sample over trigger, DC offset.
    void ConfigLocalChannel();

    /// Sets global channel-related registers at once using public set-methods.
    ///
    /// This function is private so that nobody calls it after initialization.
    /// Subsequent changes should be done via set functions.
    /// Related registers are trigger over/under threshold, enable/disable overlap.
    void ConfigChannel();

    /// Writes channel enable mask register with value from param object.
    void EnableChannels();

    /// Sets buffer and event organization related registers.
    ///
    /// Relevant registers include buffer organization, post trigger setting and custom size.
    void ConfigBuffer();

    /// Sets trigger source related registers at once by writing register directly with values
    /// from param object.
    ///
    /// This function is private so that nobody calls it after initialization.
    /// Subsequent changes should be done via set functions.
    void ConfigTrigSource();

    /// Sets front panel output related registers at once.
    ///
    /// This function is private so that nobody calls it after initialization.
    /// Subsequent changes should be done via set functions.
    void ConfigFPTrigOut();

    /// Sets front panel I/O related registers at once.
    ///
    /// This function is private so that nobody calls it after initialization.
    /// Subsequent changes should be done via set functions.
    void ConfigFPIO();
};

#endif
