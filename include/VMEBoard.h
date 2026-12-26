/// \file VMEBoard.h
/// Declares and implements the class template VMEBoard<T>, the abstract base of the classes that
/// control a physical CAEN VME board (CAENV1720 digitizer, CAENV1495 FPGA trigger board).
///
/// The template parameter T is the board's parameter class (derived from VMEBoardParameter).
/// VMEBoard provides 32-bit register read/write through the CAENVMElib bridge library and
/// helpers to set and get bit fields within a register value. Being a template, the whole
/// implementation is in this header.

#ifndef LINUX
#define LINUX
#endif

#ifndef VMEBOARD_H
#define VMEBOARD_H 1

#include "CAENVMElib.h"
#include "CAENVMEtypes.h"

#include <iostream>
#include <string>
#include <queue>
#include <deque>

using namespace std;

/// VMEBoard is the abstract base class for CAEN VME boards.
///
/// Currently digitizer V1720 and trigger V1495 are implemented.
/// The board contains a template param to store board parameters.
/// Parameter is set by SetParameters and retrieved by GetParameters.
/// The parameter object is filled from the user's configuration file by its SetParamFromConfig method.
/// It also provides Register read and write convenience functions.
template <typename T>
class VMEBoard {

public:

    /// Constructor.
    /// Upon initialization, handle is needed to access VME board.
    /// Template is used to specify and set board parameters.
    /// The registers are not written here; derived constructors do that.
    VMEBoard(int32_t _handle, T param = T());

    /// Destructor.
    virtual ~VMEBoard();

    /// Copies the argument into the member parameter object and updates the cached base address.
    /// It does not write any register.
    void SetParameters(const T& p);

    /// Returns a copy of the parameter object.
    T GetParameters() { return param; }

    /// Starts acquisition on the board.
    virtual void StartBoard() = 0;

    /// Stops acquisition on the board.
    virtual void StopBoard() = 0;

    /// Calls software reset method on the board.
    virtual void Reset() = 0;

    /// Reads register reg and prints its value in hex to standard output (debugging aid).
    void PrintRegister(uint32_t reg);

    /// Pops and returns the oldest accumulated status/error message, or "" if there is none.
    string GetMessage() {
        if (message_pipe.empty())
            return "";
        else {
            string s = message_pipe.front();
            message_pipe.pop();
            return s;
        }
    }

    /// Returns the error status of the board. 0 - no error. negative - error.
    int GetStatus() {
        return status;
    }

protected:

    /// Error status of the board. 0 - no error. negative - error.
    int status;

    /// Accumulates error messages from the class and makes them accessible to higher classes.
    queue<string> message_pipe;

    /// Appends a message to the queue read by GetMessage().
    void PushMessage(string msg) {
        message_pipe.push(msg);
    }

    /// Template member holding board parameters. It must provide GetBaseAddr().
    T param;

    /// 32-bit number identifying the connection device (used in VME access).
    int32_t handle;

    /// VME base address of the board, cached from param. All register addresses are relative to it.
    uint32_t base_addr;

    /// This method actually writes board parameters onto respective VME registers.
    virtual void Initialize() = 0;

    /// Read 32-bit data from register at offset reg from the base address.
    /// For this method to work correctly, correct handle and base_addr must be given.
    /// On a bus error a warning is printed and the read is retried once.
    uint32_t ReadRegister(uint32_t reg);

    /// Write 32-bit data onto the VME register at offset reg from the base address.
    /// Returns the CAENVMElib error code (cvSuccess on success); a warning is printed on failure.
    CVErrorCodes WriteRegister(uint32_t reg, uint32_t data);

    /// This function modifies bit fields of the variable and returns the new value.
    /// Arguments are old-value, new-value, low and high position of the bit field to modify
    /// (both inclusive; the order of l and h does not matter). If nval does not fit in the field
    /// it is clipped to the largest value that does, with a warning. If the field is out of range,
    /// an error is printed and oval is returned unchanged.
    uint32_t SetBit(uint32_t oval, int32_t nval, int l, int h);

    /// This version modifies the bit fields directly via pointer and returns the new value.
    uint32_t SetBit(uint32_t* oval, uint32_t nval, int l, int h);

    /// Returns integer corresponding to the low to high bits (inclusive) of the argument,
    /// shifted down to bit 0. Returns 0 with an error message if the field is out of range.
    uint32_t GetBit(uint32_t val, int l, int h);

};

template <class T>
VMEBoard<T>::VMEBoard(int32_t h, T p) : status(0), param(p), handle(h) {
    base_addr = param.GetBaseAddr();
    // calling abstract method in a constructor is not safe, since base constructor will be called first.
}

template <class T>
VMEBoard<T>::~VMEBoard() {;}

template <class T>
void VMEBoard<T>::SetParameters(const T& p) {
    param = p;
    base_addr = param.GetBaseAddr();
}

template <class T>
uint32_t VMEBoard<T>::ReadRegister(uint32_t reg) {
    uint32_t data = 0x0;
    CVErrorCodes er = CAENVME_ReadCycle(handle, base_addr+reg, &data, cvA32_U_DATA, cvD32);
    if (er != cvSuccess) {
        std::cerr << "WARNING: Failed to read register 0x" << std::hex << base_addr+reg << std::endl
                  << CAENVME_DecodeError(er) << std::endl;
        std::cerr.flush();

        // Retry once; the result of the second attempt is not checked.
        er = CAENVME_ReadCycle(handle, base_addr+reg, &data, cvA32_U_DATA, cvD32);
    }
    return data;
}

template <class T>
CVErrorCodes VMEBoard<T>::WriteRegister(uint32_t reg, uint32_t d) {
    uint32_t data = d;
    CVErrorCodes er = CAENVME_WriteCycle(handle, base_addr+reg, &data, cvA32_U_DATA, cvD32);
    if (er != cvSuccess) {
        std::cerr << "WARNING: Failed to write to register 0x" << std::hex << base_addr+reg
                  << " with value " << d << std::endl;
        std::cerr << CAENVME_DecodeError(er) << std::endl;
        std::cerr.flush();
    }
    // Debugging aid: uncomment to trace every register write.
    //std::cout<<" ***\tWriting register\t0x"<<std::hex<<reg<<" with value 0x"<<std::hex<<d<<std::endl;
    return er;
}

template <class T>
uint32_t VMEBoard<T>::SetBit(uint32_t oval, int32_t nval, int l, int h) {
    int nbits = 8*sizeof(oval);
    if (l < 0 || h >= nbits) {
        cout << "---\tERROR: Bitfield out of range: " << l << " " << h << endl;
        return oval;
    }
    int low = l < h ? l : h;    int high = h > l ? h : l;

    // ~((~0)<<width) is a mask with the lowest `width` bits set, i.e. the largest value of the field.
    if (nval > ~((~0)<<(high-low+1))) {
        nval = ~((~0)<<(high-low+1));
        cout << "---\tWARNING: New value out of range. Setting it to " << nval << endl;
    }

    // mask has 0s over the field [low, high] and 1s elsewhere, to keep the other bits of oval.
    // (A field ending at the top bit is handled separately: shifting by nbits is undefined.)
    uint32_t mask = 0;
    if (high < nbits-1) mask = (((~0)<<(high+1))) | ~((~0)<<low);
    else mask = ~((~0)<<low);
    return (oval & mask) | (nval<<low);
}

template <class T>
uint32_t VMEBoard<T>::SetBit(uint32_t* oval, uint32_t nval, int l, int h) {
    uint32_t old = *oval;
    *oval = SetBit(old, nval, l, h);
    return (*oval);
}

template <class T>
uint32_t VMEBoard<T>::GetBit(uint32_t val, int l, int h) {
    if (l < int(0) || h >= int(8*sizeof(val))) {
        cout << "---\tERROR: Bitfield out of range: " << l << " " << h << endl;
        return 0;
    }
    int low = l < h ? l : h;    int high = h > l ? h : l;
    uint32_t ones = -1;
    uint32_t mask = ~(ones<<(high-low+1));
    return (mask & (val>>low));
}

template <class T>
void VMEBoard<T>::PrintRegister(uint32_t reg) {
    std::cout << "Printing Register " << std::hex << reg << " :\t"
              << std::hex << ReadRegister(reg) << std::endl;
}

#endif
