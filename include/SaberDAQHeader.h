// SaberDAQHeader: a SaberDAQData object that carries an opaque block of header bytes
// instead of board data.
//
// It belongs to the old raw-file format (global header 0xaa1234aa, event header 0xee1234ee,
// closing header 0xff1234ff), which TestDAQ still produces and SaberDecoder still reads.
// Because it holds no board data, SaberDAQData::IsHeader() is true for it, so modules
// pass it along without trying to decode it.

#ifndef SABERDAQHEADER_H
#define SABERDAQHEADER_H 1

#include "SaberDAQData.h"

#include <cstring>

/// Data object carrying a raw header (a copy of an arbitrary byte block).
class SaberDAQHeader : public SaberDAQData {

public:

    SaberDAQHeader() {;}

    ~SaberDAQHeader() {
        header.clear();
    }

    /// Replaces the stored header with a copy of the first `bytes` bytes at `v`.
    void CopyHeader(void* v, int bytes) {
        char* p = reinterpret_cast<char*>(v);
        header.clear();
        for (int i = 0; i < bytes; i++) {
            header.push_back(p[i]);
        }
    }

    /// Writes the header bytes unchanged to `os` (nothing if the header is empty).
    void Write(ostream& os) {
        if (header.size() > 0)
            os.write(&header[0], header.size());
    }

    /// Always true. Note: SaberDAQData::IsHeader() is not virtual, so through a
    /// SaberDAQData pointer the base version (no board data -> true) is called instead.
    bool IsHeader() { return true;}

    /// Returns the first 32-bit word of the header (the header type marker, e.g.
    /// 0xff1234ff), or 0 if the header is empty.
    uint32_t GetHeader() {
        uint32_t val = 0;
        if (header.size() > 0)
            memcpy(&val, &header[0], sizeof(val));
        return val;
    }

private:

    vector<char> header;    ///< the header bytes

};

#endif
