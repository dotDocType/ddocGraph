namespace Demo.Sql;

public class DynamicTable
{
    public async Task Load(string tableName)
    {
        await _db.QueryAsync<int>($"SELECT * FROM {tableName}");
    }
}
