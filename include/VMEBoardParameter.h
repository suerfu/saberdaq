/// \file VMEBoardParameter.h
/// Declares VMEBoardParameter, the common base of the per-board parameter classes
/// (CAENV1720Parameter, CAENV1495Parameter).
///
/// A parameter object holds everything needed to locate a board on the VME bus (optical link
/// number, daisy-chain board number, VME base address) plus a status code and a queue of
/// messages describing problems found while reading the configuration. Derived classes add the
/// board-specific settings and the (de)serialization of those settings into a binary header.

#ifndef VMEBOARDPARAMETER_H
    #define VMEBOARDPARAMETER_H 1

#include <cstdint>
#include <map>
#include <queue>
#include <string>

using namespace std;

/// Base class for the parameters used to access and configure a CAEN VME board.
///
/// It stores how the board is reached (link number, board number in the daisy chain, VME base
/// address) and an index that identifies the board within this program. The virtual methods for
/// the binary header (GetVersion, GetHeaderSize, Serialize, Deserialize) are no-ops here and are
/// overridden by the derived classes.
class VMEBoardParameter {

public:

    /// Constructor. Sets status, link number, board number, base address and board index to 0;
    /// derived classes set their own defaults.
    VMEBoardParameter();

    /// Destructor.
    virtual ~VMEBoardParameter();

    /// Returns the VME base address of the board.
    uint32_t GetBaseAddr();

    /// Sets the VME base address of the board.
    void SetBaseAddr(uint32_t s);

    /// Returns the number of the optical/USB link through which the board is reached.
    uint32_t GetLinkNumber();

    /// Sets the link number of the board.
    void SetLinkNumber(uint32_t s);

    /// Returns the board number in the daisy chain of the link.
    /// A negative stored value (returned here as a large unsigned number) means no daisy chain.
    uint32_t GetBoardNumber();

    /// Sets the board number in the daisy chain.
    void SetBoardNumber(uint32_t s);

    /// Returns the board index.
    /// This is different from the board number, which has a physical meaning: the index is simply
    /// the order in which the board was specified (e.g. board0, board1, ... in the config file).
    uint32_t GetBoardIndex() { return board_index; }

    /// Sets the board index.
    void SetBoardIndex(uint32_t s) { board_index = s; }

    /// Pops and returns the oldest accumulated status/error message, or "" if there is none.
    string GetMessage();

    /// Returns 0 if no error occurred. A negative value means an error and the program should stop.
    int GetStatus();

    /// Returns the version number of the binary header format of the parameter class.
    virtual uint32_t GetVersion();

    /// Returns the size of the binary header for the board parameters.
    /// (Derived classes return it in 32-bit words; see the implementations.)
    virtual unsigned int GetHeaderSize();

    /// Writes the board parameters in raw binary format into the buffer p.
    virtual void Serialize(char* p);

    /// Reads the board parameters back from the raw binary buffer p.
    /// flip: whether the byte order of the buffer must be swapped (not used by current implementations).
    virtual void Deserialize(char* p, bool flip);

    /// Reverses the byte order of a 32-bit word.
    uint32_t FlipByteOrder(uint32_t);

protected:

    /// Error status of the board. 0 - no error. negative - error.
    int status;

    /// Accumulates error messages from the class and makes them accessible to higher classes.
    queue<string> message_pipe;

    /// Number of the link (optical or USB connection of the VME bridge) the board is on.
    /// By storing the link number, each board can be individually initialized.
    int32_t link_number;

    /// Position of the board in the daisy chain of its link.
    /// By storing the board number, each board can be individually initialized.
    /// Negative number means no daisy chain is used.
    /// Direct connection is considered as a daisy chain.
    int board_number;

    /// VME base address of the board.
    /// It is protected so that derived classes can access it.
    uint32_t base_addr;

    /// Index of this board. Starts from 0.
    uint32_t board_index;

//    std::map< uint32_t, pair< string, uint32_t> > register_map;

    /// Appends a message to the queue read by GetMessage().
    void PushMessage(string msg) {
        message_pipe.push(msg);
    }
};

#endif
