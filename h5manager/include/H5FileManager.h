/// \file H5FileManager.h
/// \brief Thin convenience wrapper around the HDF5 C++ API for writing saberdaq output files.
///
/// H5FileManager owns one HDF5 file at a time, keeps track of the groups it has created, and offers
/// one-call helpers to create datasets, write data and attach attributes (scalars, vectors/matrices
/// and maps of vectors) to the file root, a group or a dataset.
///
/// Most methods report failure by returning false instead of throwing. Compile with `-Ddebug` to get
/// verbose tracing on stdout.
///
/// See test/demo.cpp for a usage example.

#ifndef H5FILEMANAGER_H
    #define H5FILEMANAGER_H 1

#include "H5Cpp.h"

#include <map>
#include <vector>
#include <iostream>

using std::string;
using std::map;
using std::vector;


/// \brief Manages a single HDF5 file: opening/closing it, creating groups and datasets, and adding
///        attributes.
///
/// Typical use:
/// \code
///     H5FileManager man;
///     man.OpenFile("out.hdf5", "w+");
///     man.OpenGroup("/run0");
///     man.WriteData<float>(data, "/run0/event0", H5::PredType::NATIVE_FLOAT, 2, dims);
///     man.AddAttribute("/run0", "comment", string("hello"));
///     man.CloseFile();
/// \endcode
///
/// Objects are addressed by absolute HDF5 path. "" or "/" denotes the file root.
class H5FileManager {

public:

    // =====================================
    // Constructor & Destructor
    // =====================================

    /// Creates a manager with no file open.
    H5FileManager();

    /// Closes the groups and the file if a file is still open.
    virtual ~H5FileManager();


    // =====================================
    // File operations
    // =====================================

    /// \return Current size of the open file in bytes, or 0 if no file is open.
    unsigned int GetFileSize() {
        if (file_ptr == 0)
            return 0;
        return file_ptr->getFileSize();
    }

    bool OpenFile(const string& name, const string& flag = "rw");
        //!< Open a file specified by the file name as a string.
        //!< \param name file path.
        //!< \param flag access mode: "r" read-only, "rw" read/write an existing file (default),
        //!<             "w" create a new file (fails if it exists), "w+" create or truncate.
        //!<             Any other value is treated as "rw".
        //!< \return false if a file is already open or the file could not be opened
        //!<         (the HDF5 error message is printed).

    bool IsFileOpen() {
        return file_ptr != 0;
    }
        //!< This function helps check if H5FileManager is managing an open file.

    bool CloseFile();
        //!< Close the current file.
        //!< This method also closes all open attributes and groups.
        //!< \return false if no file was open.

    /// \return Name of the currently open file (as given to OpenFile).
    string GetFileName() { return filename; }


    // =====================================
    // Group operations
    // =====================================

    /// \brief Creates a group and all its missing parent groups, like `mkdir -p`.
    ///
    /// The name is normalised to "/foo/bar" (leading '/' added, trailing '/' removed). Groups already
    /// known to this manager are not recreated.
    /// \return false if no file is open.
    bool OpenGroup(string name);

    /// \brief Closes a group previously opened by OpenGroup.
    /// \param name full group path, exactly as stored (i.e. with a leading '/').
    /// \return false if the group is not known to this manager.
    bool CloseGroup(const string& name);


    // =====================================
    // Data operations
    // =====================================

    /// \brief Creates (or reuses) a dataset and writes \p data into it.
    /// \param data pointer to rank-dimensional data in row-major order.
    /// \param name full dataset path; its parent group must already exist.
    /// \param type HDF5 type of the elements in memory and in the file.
    /// \param rank number of dimensions.
    /// \param dims size of each dimension (rank entries).
    /// \return false if HDF5 throws a FileIException.
    template <class PtrType>
    bool WriteData(PtrType* data, string name, const H5::DataType& type, unsigned int rank,
                   unsigned int dims[]);

    /// \brief Writes \p data into an existing dataset.
    /// \return false if \p dset is null.
    template <class PtrType>
    bool WriteData(PtrType* data, const H5::DataType& type, H5::DataSet* dset);


    // =====================================
    // Dataset operations
    // =====================================

    /// \brief Creates a dataset, or opens it if a dataset with that name already exists.
    ///
    /// When the dataset already exists, \p type, \p rank and \p dims are ignored (they are not
    /// checked against the existing dataset).
    H5::DataSet CreateDataSet(string name, const H5::DataType& type, unsigned int rank,
                              unsigned int dims[]) {
        #ifdef debug
            std::cout << "CreateDataSet: Creating dataset...\n";
            std::cout << "CreateDataSet: Checking if dataset already exists...\n";
        #endif

        if (DataSetExist(name)) {
            #ifdef debug
                std::cout << "CreateDataSet: Dataset already exists. Reusing existing one...\n";
            #endif
            return file_ptr->openDataSet(name.c_str());
        }
        else {
            #ifdef debug
                std::cout << "CreateDataSet: Dataset does not exist. Creating one...\n";
            #endif
        }

        // HDF5 wants hsize_t dimensions.
        hsize_t h5dims[rank];
        for (unsigned int i = 0; i < rank; i++)
            h5dims[i] = dims[i];
        return file_ptr->createDataSet(name.c_str(), type, H5::DataSpace(rank, h5dims));
    }

    /// Opens an existing dataset by full path. Throws an H5 exception if it does not exist.
    H5::DataSet OpenDataSet(string name) {
        return file_ptr->openDataSet(name.c_str());
    }


    // =====================================
    // Attributes
    // =====================================
    //
    // In all overloads, app_name is the object the attribute is attached to: "" or "/" for the
    // file root, otherwise the full path of a group opened with OpenGroup or of an existing
    // dataset. All return false if no file is open, the object is not found, or HDF5 fails
    // (e.g. because the attribute already exists).
    //
    // The overloads without an explicit H5::DataType are only defined (in H5FileManager.cpp) for
    // the types listed there: int, float, uint32_t, uint64_t, string (and const char* for
    // vectors/maps, unsigned int for maps). For any other type, pass the H5::DataType yourself.

    /// Adds a scalar attribute of the given HDF5 type.
    template <class D>
    bool AddAttribute(string app_name, string atr_name, const D& atr, const H5::DataType&);

    /// Adds a scalar attribute, with the HDF5 type deduced from D.
    template <class D>
    bool AddAttribute(string app_name, string atr_name, const D& atr);


    /// \brief Adds a vector attribute of the given HDF5 type.
    ///
    /// With rank 1 (default) the attribute is a 1-D array of atr.size() elements. With rank > 1 the
    /// flat vector is reshaped to the dimensions in \p dim (rank entries, row-major), which must
    /// then be given.
    template <class D>
    bool AddAttribute(string app_name, string atr_name, const vector<D>& atr, const H5::DataType&,
                      int rank = 1, unsigned int dim[] = {});

    /// Adds a vector attribute, with the HDF5 type deduced from D. See the overload above.
    template <class D>
    bool AddAttribute(string app_name, string atr_name, const vector<D>& atr, int rank = 1,
                      unsigned int dim[] = {});

    /// \brief Adds a list/collection of 1-D attributes: one attribute per map entry, named by the key.
    ///
    /// Empty vectors are skipped. Stops and returns false at the first failure.
    template <class D>
    bool AddAttribute(string app_name, const std::map<string, vector<D>>& atr_map, const H5::DataType&);

    /// Same as above, with the HDF5 type deduced from D.
    template <class D>
    bool AddAttribute(string app_name, const std::map<string, vector<D>>& atr_map);


private:

    /// \brief Checks whether a group was opened through this manager (not whether it is in the file).
    /// \param name group path; a leading '/' is added if missing.
    bool GroupExist(string name) {
        if (*name.begin() != '/') {
            name = "/" + name;
        }

        if (list_group.find(name) == list_group.end()) {
            #ifdef debug
                std::cout << "GroupExist: Couldn't find entry for " << name
                          << ". Below is the whole list of groups:\n";
                for (std::map<string, H5::Group*>::iterator itr = list_group.begin(); itr != list_group.end();
                     itr++) {
                    std::cout << itr->first << '\t';
                }
                std::cout << std::endl;
            #endif
            return false;
        }
        return true;
    }

    /// \brief Checks whether a dataset with this path exists in the file, by trying to open it.
    ///
    /// Note that this turns off automatic HDF5 error printing (H5::Exception::dontPrint) for the
    /// whole program. \p warn is currently unused.
    bool DataSetExist(string name, bool warn = false) {
        H5::DataSet ds;
        try {
            H5::Exception::dontPrint();
            ds = file_ptr->openDataSet(name.c_str());
        }
        catch (H5::FileIException not_found_error) {
            #ifdef debug
                std::cout << "DataSetExist: Dataset does not exist. Exception caught." << std::endl;
            #endif
            return false;
        }
        return true;
    }


private:

    H5::H5File* file_ptr;       ///< The open file, or 0 if none.
    string filename;            ///< Name of the open file.

    std::map<string, H5::Group*> list_group;    ///< Groups opened by OpenGroup, keyed by full path.
};



template <class PtrType>
bool H5FileManager::WriteData(PtrType* data, string name, const H5::DataType& type, unsigned int rank,
                              unsigned int dims[]) {

    try {
        #ifdef debug
            std::cout << "WriteData: Attempting to write data to " << name << "\n";
            std::cout << "WriteData: Creating dataset...\n";
        #endif

        H5::DataSet dset(CreateDataSet(name, type, rank, dims));

        #ifdef debug
            std::cout << "WriteData: Dataset created\n";
            std::cout << "WriteData: Writing data...\n";
        #endif

        dset.write(data, type);

        #ifdef debug
            std::cout << "WriteData: Data written" << std::endl;
        #endif
    }
    catch (H5::FileIException error) {
        #ifdef debug
            std::cout << "Failed due to FileIException. " << std::endl;
            error.printErrorStack();
        #endif
        //std::cout << error.getDetailMsg() << std::endl;
        return false;
    }

    return true;
}


template <class PtrType>
bool H5FileManager::WriteData(PtrType* data, const H5::DataType& type, H5::DataSet* dset) {

    if (dset == 0) {
        #ifdef debug
            std::cout << "WriteData: Data writing failed due to invalid pointer to DataSet" << std::endl;
        #endif
        return false;
    }

    #ifdef debug
        std::cout << "WriteData: Data written" << std::endl;
    #endif

    dset->write(data, type);

    return true;
}



// Add an array of attributes by vector.

template <class D>
bool H5FileManager::AddAttribute(string app_name, string attr_name, const vector<D>& attr_vec,
                                 const H5::DataType& datatype, int rank, unsigned int dim[]) {

    if (!file_ptr)
        return false;

    void* foo = 0;
        // pointer to object to which attribute is added. Will point to either file, group or dataset.

    // First check if the attribute belongs to the file, a group or a dataset.
    // If group, then also check if the group has been created or not.

    bool file_attr = false;
    bool group_attr = false;

    if (app_name == "" || app_name == "/") {
        file_attr = true;
        foo = file_ptr;
    }
    else if (GroupExist(app_name)) {
        group_attr = true;
        foo = list_group[app_name];
    }
    else if (DataSetExist(app_name)) {
        // Opened here, so closed and deleted at the end of this function.
        foo = new H5::DataSet(this->OpenDataSet(app_name));
    }
    else {
        return false;
    }

    if (attr_vec.empty()) {
        return false;
    }

    // Get the dimensions accordingly.
    //
    hsize_t* dims = 0;
    if (rank == 1) {
        dims = new hsize_t(attr_vec.size());
    }
    else {
        dims = new hsize_t[rank];
        for (int r = 0; r < rank; r++)
            dims[r] = dim[r];
    }

    H5::DataSpace attr_ds = H5::DataSpace(rank, dims);
    delete dims;

    // Create the actual attribute object by calling the create method from the appropriate base object.
    //
    H5::Attribute attr;
    if (file_attr) {
        try {
            H5::Exception::dontPrint();
            attr = file_ptr->createAttribute(attr_name.c_str(), datatype, attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }
    else if (group_attr) {
        try {
            H5::Exception::dontPrint();
            attr = reinterpret_cast<H5::Group*>(foo)->createAttribute(attr_name.c_str(), datatype,
                                                                       attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }
    else {
        try {
            H5::Exception::dontPrint();
            attr = reinterpret_cast<H5::DataSet*>(foo)->createAttribute(attr_name.c_str(), datatype,
                                                                         attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }

    try {
        attr.write(datatype, attr_vec.data());
        attr.close();

        // If attribute belongs to a DataSet, then close it since it is opened in this function.
        if (!file_attr && !group_attr) {
            reinterpret_cast<H5::DataSet*>(foo)->close();
            delete reinterpret_cast<H5::DataSet*>(foo);
            foo = 0;
        }
    }
    catch (H5::AttributeIException error) {
        error.printErrorStack();
        return false;
    }

    return true;
}


// Add a collection of attributes as a map.

template <class D>
bool H5FileManager::AddAttribute(string app_name, const std::map<string, vector<D>>& atr_map,
                                 const H5::DataType& datatype) {

    if (!file_ptr)
        return false;

    typename map<string, vector<D>>::const_iterator itr;
    for (itr = atr_map.begin(); itr != atr_map.end(); itr++) {

        string attr_name = itr->first;
        vector<D> attr_vec = itr->second;
        if (attr_vec.empty())
            continue;
        if (AddAttribute<D>(app_name, attr_name, attr_vec, datatype) == false)
            return false;
    }

    return true;
}


// Add attributes individually as a single scalar.
// Previously, a vector was formed and the vector method called, where the vector method would add
// single elements as scalars. However, that approach was not consistent, as it made it impossible to
// add a vector of a single element, which is sometimes needed for channel parameters.

template <class D>
bool H5FileManager::AddAttribute(string app_name, string attr_name, const D& attr_data,
                                 const H5::DataType& datatype) {

    if (!file_ptr)
        return false;

    void* foo = 0;
        // pointer to object to which attribute is added. Will point to either file, group or dataset.

    bool file_attr = false;
    bool group_attr = false;

    if (app_name == "" || app_name == "/") {
        file_attr = true;
        foo = file_ptr;
    }
    else if (GroupExist(app_name)) {
        group_attr = true;
        foo = list_group[app_name];
    }
    else if (DataSetExist(app_name)) {
        // Opened here, so closed and deleted at the end of this function.
        foo = new H5::DataSet(this->OpenDataSet(app_name));
    }
    else {
        return false;
    }

    H5::DataSpace attr_ds = H5::DataSpace(H5S_SCALAR);

    H5::Attribute attr;
    if (file_attr) {
        try {
            H5::Exception::dontPrint();
            attr = file_ptr->createAttribute(attr_name.c_str(), datatype, attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }
    else if (group_attr) {
        try {
            H5::Exception::dontPrint();
            attr = reinterpret_cast<H5::Group*>(foo)->createAttribute(attr_name.c_str(), datatype,
                                                                       attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }
    else {
        try {
            H5::Exception::dontPrint();
            attr = reinterpret_cast<H5::DataSet*>(foo)->createAttribute(attr_name.c_str(), datatype,
                                                                         attr_ds);
        }
        catch (H5::AttributeIException error) {
            // Print( error.getDetailMsg(), ERR);
            return false;
        }
    }

    try {
        attr.write(datatype, &attr_data);
        attr.close();

        // If attribute belongs to a DataSet, then close it since it is opened in this function.
        if (!file_attr && !group_attr) {
            reinterpret_cast<H5::DataSet*>(foo)->close();
            delete reinterpret_cast<H5::DataSet*>(foo);
            foo = 0;
        }
    }
    catch (H5::AttributeIException error) {
        error.printErrorStack();
        return false;
    }

    return true;
}

#endif
