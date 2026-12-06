# H5FileManager
Utility class for managing HDF5 output.

It is compiled into libsaberdaq.so by the saberdaq CMake build. To build it and its examples
(`test/demo.cpp`, `test/test_hdf5.cpp`) on their own:

```
cmake -S . -B build              # add -DSABERDAQ_HDF5_ROOT=<HDF5 prefix> if HDF5 is not in
cmake --build build              # /usr/local/HDF_Group/HDF5/1.14.6
cd build && ./h5manager_demo     # writes demo.hdf5
ctest --test-dir build           # runs both examples
```
