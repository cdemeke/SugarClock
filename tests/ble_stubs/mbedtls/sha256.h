#pragma once
// Only equality matters to the retry check, so a simple stand-in is enough.
inline int mbedtls_sha256_ret(const unsigned char* in,size_t n,unsigned char* out,int) {
 for(int i=0;i<32;++i) out[i]=(unsigned char)i;
 for(size_t i=0;i<n;++i) out[i%32]=(unsigned char)(out[i%32]*31+in[i]);
 return 0;
}
