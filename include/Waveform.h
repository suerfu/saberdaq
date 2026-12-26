// Waveform: a thin templated wrapper around std::vector holding one sampled waveform,
// with a few pulse-analysis helpers. It can store various sample types: e.g. uint16_t for
// raw digitizer counts (see SaberRawWaveform) or float for processed waveforms.

#ifndef WAVEFORM_H
#define WAVEFORM_H 1

#include <vector>
#include <algorithm>
#include <iostream>

using std::vector;
using std::cout;
using std::endl;

/// Sampled waveform with samples of type T.
template < class T >
class Waveform {

public:

    Waveform() {;}

    Waveform(vector<T> vec) { waveform = vec;}

    ~Waveform() {}

    Waveform(const Waveform& rhs) { waveform = rhs.waveform;}

    Waveform& operator=(const Waveform& rhs) {
        waveform = rhs.waveform;
        return *this;
    }

    unsigned int size() { return waveform.size(); }

    bool empty() { return waveform.empty(); }

    void push_back(T obj) { waveform.push_back(obj); }

    void reserve(int n) { waveform.reserve(n); }

    T& operator[](int index) { return waveform[index]; }

    //const T& operator[]( int index){ return waveform[index]; }

    void clear() { waveform.clear(); }

    /// Pulse height: the minimum sample in [a, b) (i.e. for negative pulses).
    virtual float Height(unsigned int a, unsigned int b) {
        return *std::min_element(waveform.begin() + a, waveform.begin() + b);
    }

    /// Pulse integral from sample a to sample b (trapezoidal rule, in units of samples).
    /// Note that it reads sample b, so b must be smaller than size().
    virtual float Integral(unsigned int a, unsigned int b) {
        float integral = 0;
        for (unsigned int i = a; i < b; i++) {
            integral += ((*this)[i] + (*this)[i + 1]) / 2;
        }
        return integral;
    }

    /// Charge-weighted mean time: the sample-value-weighted mean of the sample index over
    /// [a, b), measured from a (in samples).
    virtual float CWMT(unsigned int a, unsigned int b) {
        float sum = 0;
        float weight = 0;
        for (unsigned int i = a; i < b; i++) {
            sum += (i - a) * (*this)[i];
            weight += (*this)[i];
        }
        return sum / weight;
    }


    int Max() { return *std::max_element(waveform.begin(), waveform.end());}

    int Min() { return *std::min_element(waveform.begin(), waveform.end());}

    /// Index of the maximum sample.
    int MaxPosition() { return *std::max_element(waveform.begin(), waveform.end()) - waveform.begin();}

    /// Index of the minimum sample.
    int MinPosition() { return *std::min_element(waveform.begin(), waveform.end()) - waveform.begin();}

    typename vector<T>::iterator begin() { return waveform.begin();}

    typename vector<T>::iterator end() { return waveform.end();}

    typename vector<T>::const_iterator cbegin() const { return waveform.cbegin();}

    typename vector<T>::const_iterator cend() const { return waveform.cend();}

private:

    vector< T > waveform;   ///< the samples

};

#endif
