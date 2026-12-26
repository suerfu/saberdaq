// VMEBoardParameter.cpp
// Implements VMEBoardParameter, the common base of the board parameter classes: accessors for
// the VME addressing information (link, daisy-chain board number, base address), the
// status/message queue, and empty default implementations of the binary header interface.

#include "VMEBoardParameter.h"

using namespace std;

VMEBoardParameter::VMEBoardParameter() {
    status = 0;
    link_number = 0;
    board_number = 0;
    base_addr = 0x0;
    board_index = 0;
}

VMEBoardParameter::~VMEBoardParameter() {;}

uint32_t VMEBoardParameter::GetLinkNumber() {
    return link_number;
}

void VMEBoardParameter::SetLinkNumber(uint32_t s) {
    link_number = s;
}

uint32_t VMEBoardParameter::GetBoardNumber() {
    return board_number;
}

void VMEBoardParameter::SetBoardNumber(uint32_t s) {
    board_number = s;
}

uint32_t VMEBoardParameter::GetBaseAddr() {
    return base_addr;
}

void VMEBoardParameter::SetBaseAddr(uint32_t s) {
    base_addr = s;
}

string VMEBoardParameter::GetMessage() {
    if (message_pipe.empty())
        return "";
    else {
        string s = message_pipe.front();
        message_pipe.pop();
        return s;
    }
}

int VMEBoardParameter::GetStatus() {
    return status;
}

// The base class has no header of its own: version 0, size 0, and (de)serialization does nothing.
uint32_t VMEBoardParameter::GetVersion() {
    return 0;
}

unsigned int VMEBoardParameter::GetHeaderSize() {
    return 0;
}

void VMEBoardParameter::Serialize(char* p) {}

void VMEBoardParameter::Deserialize(char* p, bool flip_byte=false) {}

// Reverses the order of the 4 bytes of a 32-bit word (big <-> little endian).
uint32_t VMEBoardParameter::FlipByteOrder(uint32_t input) {
    uint32_t output;
    char* p = reinterpret_cast<char*>(&input);
    char* q = reinterpret_cast<char*>(&output);
    for (int i = 0; i < 4; i++) {
        *(q+i) = *(p+3-i);
    }
    return output;
}
