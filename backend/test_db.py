
from database import engine

try:
    with engine.connect() as connection:
        print("MEMORA AI database connected successfully!")

except Exception as e:
    print("Database connection failed:")
    print(e)
