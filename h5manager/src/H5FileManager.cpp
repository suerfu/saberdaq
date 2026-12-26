/// \file H5FileManager.cpp
/// \brief Implementation of H5FileManager's file and group handling, and the explicit
///        specializations of AddAttribute that pick the HDF5 data type from the C++ type.
///
/// The generic AddAttribute templates (which take an explicit H5::DataType) live in the header.

#include "H5FileManager.h"

#include <iostream>
#include <cstring>

using std::cout;
using std::endl;
using H5::Group;


H5FileManager::H5FileManager() {
    file_ptr = 0;
    filename = "";
}


H5FileManager::~H5FileManager() {
    // If file is still open, close it (CloseFile also closes and deletes the groups).
    CloseFile();
}


bool H5FileManager::OpenFile(const string& name, const string& f) {

    if (file_ptr != 0)
        return false;

    // Translate the fopen-like flag into an HDF5 access mode; default is read/write.
    unsigned int flag = H5F_ACC_RDWR;
    if (f == "r")
        flag = H5F_ACC_RDONLY;
    else if (f == "w")
        flag = H5F_ACC_EXCL;
    else if (f == "w+")
        flag = H5F_ACC_TRUNC;

    try {
        file_ptr = new H5::H5File(name.c_str(), flag);
    }
    catch (H5::FileIException err) {
        std::cout << "Error: " << err.getCDetailMsg() << std::endl;
        return false;
    }
    filename = name;
    return true;
}


bool H5FileManager::CloseFile() {
    if (file_ptr != 0) {
        for (map<string, H5::Group*>::iterator itr = list_group.begin(); itr != list_group.end(); itr++) {
            if (itr->second != 0) {
                itr->second->close();
                delete itr->second;
            }
        }
        list_group.clear();
        file_ptr->close();
        delete file_ptr;
        file_ptr = 0;
        return true;
    }
    return false;
}


bool H5FileManager::OpenGroup(string name) {

    if (file_ptr == 0)
        return false;

    // Check and convert name to standard format: /foo/bar

    if (!name.empty() && *(name.end() - 1) == '/')
        name.erase(name.end() - 1);

    if (name.empty() || *(name.begin()) != '/')
        name = "/" + name;

    // The root group is the file itself (attributes on "/" go to the file).
    if (name == "/")
        return true;

    // Walk the path one component at a time ("/foo", then "/foo/bar", ...) and create each group
    // that this manager has not created yet, so that parents exist before their children.
    std::size_t pos = 0;

    do {
        pos = name.find('/', pos + 1);  // position of the next '/' separating path components
        string gname = name.substr(0, pos);     // group name

        std::map<string, Group*>::iterator itr = list_group.find(gname);
        if (itr == list_group.end()) {
            // The group may already be in the file (file opened "rw"): open it instead of creating it.
            try {
                if (file_ptr->nameExists(gname))
                    list_group[gname] = new Group(file_ptr->openGroup(gname.c_str()));
                else
                    list_group[gname] = new Group(file_ptr->createGroup(gname.c_str()));
            }
            catch (H5::Exception& err) {
                std::cout << "Error: " << err.getCDetailMsg() << std::endl;
                return false;
            }
        }
    } while (pos != std::string::npos);

    return true;
}


bool H5FileManager::CloseGroup(const string& gname) {

    // Same normalisation as OpenGroup: groups are stored as "/foo/bar".
    string name = gname;
    if (!name.empty() && *(name.end() - 1) == '/')
        name.erase(name.end() - 1);
    if (name.empty() || *(name.begin()) != '/')
        name = "/" + name;

    std::map<string, H5::Group*>::iterator itr = list_group.find(name);
    if (itr != list_group.end()) {
        itr->second->close();
        delete itr->second;
        list_group.erase(itr);
        return true;
    }
    return false;
}


// ====================================================================================
// Specializations that choose the HDF5 data type from the C++ type.
// Strings are stored as variable-length C strings (H5T_VARIABLE).
// ====================================================================================

// ------------------------------------------------------------------------------------
// Operations with map.

template <>
bool H5FileManager::AddAttribute<int>(string app_name, const std::map<string, vector<int>>& atr_map) {
    return AddAttribute<int>(app_name, atr_map, H5::PredType::NATIVE_INT);
}

template <>
bool H5FileManager::AddAttribute<unsigned int>(string app_name,
                                               const std::map<string, vector<unsigned int>>& atr_map) {
    return AddAttribute<unsigned int>(app_name, atr_map, H5::PredType::NATIVE_UINT);
}

template <>
bool H5FileManager::AddAttribute<float>(string app_name, const std::map<string, vector<float>>& atr_map) {
    return AddAttribute<float>(app_name, atr_map, H5::PredType::NATIVE_FLOAT);
}

template <>
bool H5FileManager::AddAttribute<const char*>(string app_name,
                                              const std::map<string, vector<const char*>>& atr_map) {
    return AddAttribute<const char*>(app_name, atr_map, H5::StrType(H5::PredType::C_S1, H5T_VARIABLE));
}

/// HDF5 variable-length strings are written from an array of char pointers, so convert the strings
/// to a map of c_str() pointers (valid as long as atr_map is) and write that.
template <>
bool H5FileManager::AddAttribute<string>(string app_name, const std::map<string, vector<string>>& atr_map) {

    std::map<string, vector<const char*>> cstr;

    std::map<string, vector<string>>::const_iterator itr;
    for (itr = atr_map.begin(); itr != atr_map.end(); itr++) {
        for (vector<string>::const_iterator itr2 = itr->second.cbegin(); itr2 != itr->second.cend(); itr2++) {
            cstr[itr->first].push_back(itr2->c_str());
        }
    }
    return AddAttribute<const char*>(app_name, cstr, H5::StrType(H5::PredType::C_S1, H5T_VARIABLE));
}


// ------------------------------------------------------------------------------------
// Operations on vector.

template <>
bool H5FileManager::AddAttribute<int>(string app_name, string atr_name, const vector<int>& atr, int rank,
                                      unsigned int dim[]) {
    return AddAttribute<int>(app_name, atr_name, atr, H5::PredType::NATIVE_INT, rank, dim);
}

template <>
bool H5FileManager::AddAttribute<float>(string app_name, string atr_name, const vector<float>& atr, int rank,
                                        unsigned int dim[]) {
    return AddAttribute<float>(app_name, atr_name, atr, H5::PredType::NATIVE_FLOAT, rank, dim);
}

template <>
bool H5FileManager::AddAttribute<uint32_t>(string app_name, string atr_name, const vector<uint32_t>& atr,
                                           int rank, unsigned int dim[]) {
    return AddAttribute<uint32_t>(app_name, atr_name, atr, H5::PredType::NATIVE_UINT32, rank, dim);
}

template <>
bool H5FileManager::AddAttribute<uint64_t>(string app_name, string atr_name, const vector<uint64_t>& atr,
                                           int rank, unsigned int dim[]) {
    return AddAttribute<uint64_t>(app_name, atr_name, atr, H5::PredType::NATIVE_UINT64, rank, dim);
}

/// Strings are converted to c_str() pointers, which is what HDF5 variable-length strings expect.
template <>
bool H5FileManager::AddAttribute<string>(string app_name, string atr_name, const vector<string>& atr, int rank,
                                         unsigned int dim[]) {
    vector<const char*> cstr;
    for (unsigned int i = 0; i < atr.size(); i++)
        cstr.push_back(atr[i].c_str());
    return AddAttribute<const char*>(app_name, atr_name, cstr, H5::StrType(H5::PredType::C_S1, H5T_VARIABLE),
                                     rank, dim);
}

template <>
bool H5FileManager::AddAttribute<const char*>(string app_name, string atr_name, const vector<const char*>& atr,
                                              int rank, unsigned int dim[]) {
    return AddAttribute<const char*>(app_name, atr_name, atr, H5::StrType(H5::PredType::C_S1, H5T_VARIABLE),
                                     rank, dim);
}


// ------------------------------------------------------------------------------------
// Operations on scalar.

template <>
bool H5FileManager::AddAttribute<int>(string app_name, string atr_name, const int& atr) {
    return AddAttribute<int>(app_name, atr_name, atr, H5::PredType::NATIVE_INT);
}

template <>
bool H5FileManager::AddAttribute<float>(string app_name, string atr_name, const float& atr) {
    return AddAttribute<float>(app_name, atr_name, atr, H5::PredType::NATIVE_FLOAT);
}

template <>
bool H5FileManager::AddAttribute<uint32_t>(string app_name, string atr_name, const uint32_t& atr) {
    return AddAttribute<uint32_t>(app_name, atr_name, atr, H5::PredType::NATIVE_UINT32);
}

template <>
bool H5FileManager::AddAttribute<uint64_t>(string app_name, string atr_name, const uint64_t& atr) {
    return AddAttribute<uint64_t>(app_name, atr_name, atr, H5::PredType::NATIVE_UINT64);
}

/// Written as a scalar variable-length string: HDF5 reads the char pointer, hence the c_str().
template <>
bool H5FileManager::AddAttribute<string>(string app_name, string atr_name, const string& atr) {
    return AddAttribute<const char*>(app_name, atr_name, atr.c_str(),
                                     H5::StrType(H5::PredType::C_S1, H5T_VARIABLE));
}

/*
template <>
bool H5FileManager::AddAttribute<const char*>( string app_name, string atr_name, const char* &atr ){
    string str( atr );
    return AddAttribute<string>( app_name, atr_name, str );
}
*/
