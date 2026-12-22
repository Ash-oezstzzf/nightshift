"""The test suite. Password hashing is slow on purpose, and the suite signs in hundreds of times, so the tests
run it at a low cost. `REAL_SCRYPT` keeps the shipped (n, r, p) for the test that checks them."""

from nightshift.security import passwords

REAL_SCRYPT = (passwords.SCRYPT_N, passwords.SCRYPT_R, passwords.SCRYPT_P)
passwords.SCRYPT_N, passwords.SCRYPT_P = 2**10, 1
