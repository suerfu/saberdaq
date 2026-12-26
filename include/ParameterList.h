/// \file ParameterList.h
/// Declares a small template container that maps parameter names to values of type T,
/// with add / set / get / find / remove operations.
///
/// Note: this header is not included by any other file of the project and is not compilable as
/// written (the class has no name although its members are called ParameterList, `string` is
/// used unqualified, and the dependent type map<string, T>::iterator lacks `typename`).
/// It is kept only for reference.

#ifndef PARAMETERLIST
    #define PARAMETERLIST

#include <map>
#include <string>

using std::map;

/// Name -> value table of parameters of type T.
template < class T >

class {

public:

    /// Constructor. Nothing to be done.
    ParameterList() {}

    /// Destructor. Nothing to be done.
    ~ParameterList() {}

    /// Adds parameter name with a default-constructed value (no effect if name already exists).
    void Add(string name) {
        parameters.insert(std::pair< string, T >(name, T()));
    }

    /// Adds parameter name with value val (no effect if name already exists).
    void Add(string name, T val) {
        parameters.insert(std::pair< string, T >(name, val));
    }

    /// Sets parameter name to val, adding it if it does not exist.
    void Set(string name, T val) {
        parameters[name] = val;
    }

    /// Returns the value of parameter name, or T() if it does not exist.
    /// found is set to whether the parameter exists.
    T Get(string name, bool& found) {
        found = Find(name);
        if (found)
            return parameters[name];
        else
            return T();
    }

    /// Removes parameter name if it exists.
    void Rm(string name) {
        map<string, T>::iterator itr = parameters.find(name);
        if (itr != parameters.end())
            parameters.erase(itr);
    }

    /// Returns true if parameter name exists.
    bool Find(string name) {
        map<string, T>::iterator itr = parameters.find(name);
        if (itr != parameters.end())
            return true;
        else
            return false;
    }

    /// Removes all parameters.
    void Clear() {
        parameters.clear();
    }

private:

    /// The name -> value table.
    map< string, T > parameters;

};

#endif
