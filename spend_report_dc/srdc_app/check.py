# def normalize_upc(upc_code, count=12, prefix_on_exact=False):
#     """
#     Normalizes the UPC code based on given criteria.

#     - Pads with leading zeros if less than `count` digits.
#     - Trims to `out_count` digits if more than `count` digits.
#     - Adds a '0' prefix if `prefix_on_exact` is True and the code length matches `count`.

#     Args:
#         upc_code (str): The original UPC code.
#         count (int): The expected length of the input UPC code.
#         out_count (int): The desired output length of the UPC code.
#         prefix_on_exact (bool): Whether to prefix with '0' if the code length matches `count`.

#     Returns:
#         str: The normalized UPC code.
#     """
#     upc_code = str(upc_code)

#     if len(upc_code) < count:
#         return upc_code.zfill(12)
#     elif len(upc_code) > count:
#         return upc_code[:12]
#     else:
#         return "0" + upc_code if prefix_on_exact else upc_code


# def normalize_upc_1(upc_code):
#     upc_code = str(upc_code)
#     if len(upc_code) < 12:
#         return upc_code.zfill(12)
#     elif len(upc_code) > 12:
#         return upc_code[:12]
#     else:
#         return upc_code

# def normalize_upc_2(upc_code):
#     upc_code = str(upc_code)
#     if len(upc_code) < 11:
#         return upc_code.zfill(12)
#     elif len(upc_code) > 11:
#         return "0"+upc_code[:11]
#     else:
#         return "0" + upc_code


# # Simulating GetCompleteUPC
# print(normalize_upc_1("887621663601"))  # Output: '000000012345'
# print(normalize_upc("783643189191", count=12))  # Output: '123456789012'

# # Simulating GetInrsUPC
# print(normalize_upc("783643227260", count=11, prefix_on_exact=True))  # Output: '000000012345'
# print(normalize_upc("195125075171", count=11, prefix_on_exact=True))  # Output: '012345678901'
def normalize_upc_1(upc_code):
    upc_code = str(upc_code)
    if upc_code.upper() == "NULL":
        return upc_code
    if len(upc_code) < 12:
        return upc_code.zfill(12)
    elif len(upc_code) > 12:
        return upc_code[:12]
    else:
        return upc_code


def trim_leading_zeros(input_string):
    # Check if the input is a string
    if isinstance(input_string, str):
        # Remove leading zeros
        return input_string.lstrip('0')
    return input_string  # Return the original value if it's not a string

# Test the function
test_inputs = [
    "012345",      # Leading zero
    "000123",      # Multiple leading zeros
    "123450",      # No leading zero
    "Null",         # Only zeros
    "0012300123",  # Leading and middle zeros
    "SampleText",  # Non-numeric string
]

for input_string in test_inputs:
    result = normalize_upc_1(trim_leading_zeros(input_string))

    print(f"Input: '{input_string}' -> Output: '{result}'")



