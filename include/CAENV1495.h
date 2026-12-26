/// \file CAENV1495.h
/// Declares CAENV1495, the control class of the CAEN V1495 FPGA board programmed as the
/// global trigger logic: coincidence of the NaI crystal signals, majority of the liquid
/// scintillator veto signals, and the resulting trigger output (see V1495_OMODE).
///
/// The settings are held in a CAENV1495Parameter object; the registers are described in
/// CAENV1495Parameter.h (V1495_REG).

#ifndef LINUX
    #define LINUX
#endif

#ifndef CAENV1495_H
#define CAENV1495_H

#include "CAENVMElib.h"
#include "CAENVMEtypes.h"
#include "VMEBoard.h"
#include "CAENV1495Parameter.h"

/// This class implements access and control of the physical V1495 board.
///
/// SetXXX methods will first modify data member in the CAENV1495Parameter class member,
/// then call relevant ConfigRegister methods to write value onto the registers.
/// GetXXX methods read the value back from the register.
///
/// Bits of the control register REG_CTRL:
///     [0] run (1 = start), [1] reset (active low), [3:2] output mode, [4] crystal re-trigger,
///     [5] veto re-trigger, [15:6] veto mask, [19:16] majority level, [22:20] signal delay,
///     [30:23] trigger output duration.
class CAENV1495 : public VMEBoard<CAENV1495Parameter> {

public:

    /// Constructor. Stores the parameters, resets the board and writes all registers.
    CAENV1495(int32_t h, CAENV1495Parameter p = CAENV1495Parameter());

    /// Destructor. Since no memory is allocated, do nothing.
    ~CAENV1495();

    /// To start board, both write start bit and clear the reset bit by writing 0b11 to bits [1:0].
    void StartBoard();

    /// To stop board write 0 to bit[0]
    void StopBoard();

    /// To reset, temporarily set bit[1] to 0.
    void Reset();

    /// Sets the output mode (write to register).
    ///
    /// Output mode represented as enum, bit[3:2]
    /// First set the parameter, and call ConfigControlReg() to update.
    void SetOutputMode(V1495_OMODE mode);

    /// Retrieves output mode from register.
    ///
    /// output mode is enum type, explicit static cast is needed to convert from int to enum.
    V1495_OMODE GetOutputMode();

    /// Write to register to enable retrig on crystal (1st arg) and liquid scintillator (2nd arg).
    void EnableRetrigger(bool crystal, bool veto);

    /// Sets liquid scintillator mask. Input is 32-bit, but will be masked with 0x3ff to take only
    /// first 10 bits.
    void SetVetoMask(uint32_t mask);

    /// Returns an integer corresponding to the liquid scintillator mask.
    uint32_t GetVetoMask();

    /// Sets liquid scintillator majority level (values above 10 are set to 10).
    void SetMajorityLevel(uint32_t level);

    /// Retrieves liquid scintillator majority level stored on the register.
    uint32_t GetMajorityLevel();

    /// Sets signal delay (3 bits), effective only in veto mode.
    void SetSignalDelay(uint32_t delay);

    /// Retrieves value of signal delay from register.
    uint32_t GetSignalDelay();

    /// Sets trigger output duration (8 bits).
    /// First update member variable, and then write onto register by calling relevant Config method.
    void SetTriggerTime(uint32_t time);

    /// Returns trigger time stored on the register.
    uint32_t GetTriggerTime();

    /// Updates member variable for crystal coincidence window length (16 bits) and writes register
    /// via Config function.
    void SetGateLenXystal(uint32_t time);

    /// Returns value stored in the register.
    uint32_t GetGateLenXystal();

    /// Updates member variable for liquid scintillator coincidence window length (16 bits) and
    /// writes register via Config function.
    void SetGateLenVeto(uint32_t time);

    /// Returns value stored in the register.
    uint32_t GetGateLenVeto();

    /// Changes member variable for dead time (16 bits) and updates register via relevant Config method.
    void SetDeadTime(uint32_t time);

    /// Retrieves dead time from register.
    uint32_t GetDeadTime();

    /// Changes member variable for veto window length (16 bits) and updates register via relevant
    /// Config method.
    void SetVetoTime(uint32_t time);

    /// Retrieves veto time from register.
    uint32_t GetVetoTime();

    /// Generates trigger upon write access.
    void TriggerFPGA();

private:

    /// Initialize will call all Config methods successively. It is used upon construction.
    void Initialize();

    /// Updates control register with values from member variable CAENV1495Parameter.
    ///
    /// Updated members are output mode, re-trigger, liquid scintillator mask, majority level,
    /// trigger delay in veto mode, and trigger output duration.
    /// Bits [1:0] (run, reset) are written as 0.
    void ConfigControlReg();

    /// Updates Gate Length Register with values in the member variable CAENV1495Parameter.
    ///
    /// crystal and liquid scintillator coincidence window will be updated.
    void ConfigInputGate();

    /// Updates dead time and veto window length.
    void ConfigDeadTime();
};

#endif
