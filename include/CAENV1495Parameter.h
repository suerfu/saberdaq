/// \file CAENV1495Parameter.h
/// Declares the trigger output modes (V1495_OMODE), the register addresses (V1495_REG) and the
/// parameter class CAENV1495Parameter of the CAEN V1495 FPGA board used as global trigger logic.
///
/// CAENV1495Parameter is filled from the configuration file (SetParamFromConfig), used by
/// CAENV1495 to program the board, and can write itself into a binary header
/// (Serialize/Deserialize) or into HDF5 attributes (ExportHDF5).

#ifndef CAENV1495PARAMETER_H
#define CAENV1495PARAMETER_H

#include <cstdint>

#include "VMEBoardParameter.h"
#include "ConfigParser.h"

#include "H5FileManager.h"

/// Enum for four different trigger output modes for V1495 board.
///
/// In VETO mode NaI coincident signals are vetoed by majority trigger of liquid scintillator.
/// In CRYSTAL mode, output is solely triggered by coincidence of NaI crystal.
/// In LSCINTILLATOR mode, output is solely triggered by majority trigger of liquid scintillator.
/// In CALIBRATION mode, output is triggered by the presence of either crystal coincidence or
/// majority trigger of liquid scintillator.
/// The enumeration is in this order because the numerical number of each item corresponds to the
/// register value that must be written to the FPGA register.
enum V1495_OMODE {
    VETO = 0,
    CRYSTAL = 1,
    LSCINTILLATOR = 2,
    CALIBRATION = 3
};

/// Register address of V1495 FPGA board.
///
/// REG_CTRL (register control) controls start, stop of run, majority level, veto mask, output
/// duration, etc. (bit layout in CAENV1495.h).
/// GATE_LEN controls the coincidence window of NaI crystal detector (first 16 bits) and liquid
/// scintillator (last 16-bit).
/// DEAD_TIME controls the dead time after successful trigger (first 16-bit) and veto window
/// (last 16-bit, useful only in the veto mode).
/// SOFT_TRIG generates software trigger upon write access. There is no way to disable this feature.
/// TIME_BOMB prevents board hanging up due to time bomb triggered. This register will be disabled
/// in the entire application.
enum V1495_REG {
    REG_CTRL = 0x1030,
    GATE_LEN = 0x1034,
    DEAD_TIME = 0x1038,
    SOFT_TRIG = 0x1042,
    TIME_BOMB = 0x100C
};

/// class containing relevant parameters for V1495 board.
///
/// The public data members are the settings that CAENV1495 writes to the board registers.
class CAENV1495Parameter : public VMEBoardParameter {

public:

    /// Constructor. Sets default values (board disabled, base address 0x10000000, CRYSTAL mode, ...).
    CAENV1495Parameter();

    /// Destructor.
    ~CAENV1495Parameter();

    /// Return a string summarizing all parameters.
    string GetPrintString();

    /// Reads the parameters from the configuration parser, from directory s (ending with "/").
    /// If the directory is missing or the trigger mode is invalid, a message is queued and the
    /// status is set to -1 (see GetMessage / GetStatus).
    void SetParamFromConfig(ConfigParser*, string s = "/module/daq/logic_trigger/");

    /// Output mode.
    V1495_OMODE output_mode;

    /// convert the specified output mode to actual string describing the mode.
    string GetModeString(V1495_OMODE);

    /// Enable crystal re-trigger (extend previous trigger upon arrival of next trigger).
    bool retrig_xystal;

    /// Enable liquid scintillator re-trigger.
    bool retrig_veto;

    /// Mask for liquid scintillator signals (10 bits).
    uint32_t veto_mask;

    /// Majority level for triggering the liquid scintillator.
    uint32_t maj_lev;

    /// Delays crystal coincidence trigger to allow for veto.
    uint32_t sig_delay;

    /// Duration of global trigger output.
    uint32_t trig_time;

    /// Crystal coincidence window.
    uint32_t gate_len_xystal;

    /// Liquid scintillator coincidence window.
    uint32_t gate_len_veto;

    /// Dead time imposed after successful global trigger.
    uint32_t dead_time;

    /// Veto window. Useful only in veto mode.
    uint32_t veto_time;

    /// Whether this board is enabled or not.
    bool enable;

    /// Returns the size of the binary header written by Serialize, in 32-bit words (fixed, 16).
    unsigned int GetHeaderSize();

    /// Writes the parameters as 16 32-bit words into p. The block starts and ends with the
    /// marker 0xae1234ae.
    void Serialize(char* p);

    /// Reads a header written by Serialize from the current position of the file.
    void Deserialize(ifstream& p);

    /// Reads a header written by Serialize from the buffer p. flip is not used.
    void Deserialize(char* p, bool flip = false);

    /// Version of the binary header written by Serialize.
    uint32_t GetVersion() { return 0; }

    /// Export the parameter settings as attributes of the HDF5 group /logic_trigger.
    /// Does nothing if the H5 Manager has no open file.
    void ExportHDF5(H5FileManager* h5man);

};

#endif
